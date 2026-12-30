"""All terminal functions. Each returns a panel dict the page renders generically:
{title, sub, kpis:[{k,v,fmt}], notes:[], tabs:[{param,options,current}], blocks:[table|chart|text|links|grid], source}
Free data only: yfinance, SEC EDGAR (edgartools), U.S. Treasury, NY Fed, BLS, OpenBB, QuantLib, Riskfolio-Lib.
"""
import io, os, json, math, time, pickle, hashlib, secrets, pathlib, threading, contextlib, datetime as dt
import numpy as np
import pandas as pd
import requests

import rt_config
import rt_state as S

ROOT = pathlib.Path(__file__).resolve().parent
DATA = ROOT / "data"
(DATA / "cache").mkdir(parents=True, exist_ok=True)
(DATA / "notes").mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ per-user data (hosted mode keeps one folder per signed-in user)
def uid():
    try:
        return S.USER.get()
    except Exception:
        return None


def hosted():
    return os.environ.get("RT_MODE", "").strip().lower() == "hosted"


def udir():
    u = uid()
    if not u:
        return DATA
    d = DATA / "users" / u
    d.mkdir(parents=True, exist_ok=True)
    return d


def wl_file():
    return udir() / "watchlist.json"


def port_file():
    return (udir() / "portfolio.csv") if uid() else (ROOT / "portfolio.csv")


def notes_dir():
    d = udir() / "notes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def alerts_file():
    return udir() / "alerts.json"


def topic_file():
    return udir() / "ntfy_topic.txt"
UA = {"User-Agent": "research-terminal/1.0 (personal research use)"}
AMBER, WHITE, GREY, UP, DN = "#ffb000", "#e8e6e1", "#8f8a80", "#3ddc84", "#ff5f56"
PALETTE = [AMBER, WHITE, "#3ddc84", "#ff5f56", "#c586ff", "#ff8c42", "#8f8a80", "#f5e663"]


class _Pages(dict):
    """Looking a page up also asks whether it exists for this person (a "gate"). For everyone else it is an unknown page like any other."""

    def get(self, k, default=None):
        v = super().get(k, default)
        if isinstance(v, dict) and v.get("gate"):
            try:
                return v if v["gate"]() else default
            except Exception:
                return default
        return v


FUNCS = _Pages()
# Pages that only show market data. They may answer at once with the last copy while the new one is fetched (the page then asks again).
# Never add anything that trades, posts or saves: PAPER, PTAB, IDEAS and friends must always wait for the real price.
FAST_OK = {"quote", "tape", "today", "home2", "wl", "mhub", "cfeed", "sheet", "line", "gp", "comp", "des", "mkt", "map", "n", "rv", "dcf", "ee", "ins", "hds", "omon", "scr", "fa", "cf",
           "ycrv", "eco", "fed", "odds", "cot", "auc", "gex", "flow", "cal", "ern", "vol", "seas", "corr", "rot", "ibuy", "wire", "world", "breadth", "uvol", "sqz", "tsy", "fx",
           "energy", "divcal", "div", "score", "funds", "own", "etf", "ipo", "port", "screen", "feed", "follow", "diff", "txt", "risk"}
JOBS = []  # (name, function): what the page files listed in MORE_FILES want done once a minute by the background jobs


def fn(name, desc, usage, ticker=True, group="Equity", hidden=False):
    def deco(f):
        FUNCS[name.lower()] = {"fn": f, "desc": desc, "usage": usage, "ticker": ticker, "group": group, "hidden": hidden}
        return f
    return deco


# ------------------------------------------------------------------ helpers
def _note_age(t0, ttl, stale=False):
    """Remember how old the data on this page is (only for fast-moving data), for the Live / Delayed badge."""
    box = S.ASOF.get() if hasattr(S, "ASOF") else None
    if box is None or ttl > 300:
        return
    box["t"] = min(box.get("t", t0), t0)
    if stale:
        box["stale"] = True


def _note_hit(e, ttl):
    """The same for a saved copy (when it was fetched, value, and the third thing only when a source did not answer while it was made:
    when the oldest numbers in it are from)."""
    old = e[2] if len(e) > 2 else None
    if old:
        _note_age(old, 0, stale=True)
    else:
        _note_age(e[0], ttl)


def _note_old():
    """The answer uses a copy that is being refreshed right now: the page asks again a moment later."""
    box = S.ASOF.get() if hasattr(S, "ASOF") else None
    if box is not None:
        box["old"] = True


def _fast_on():
    v = getattr(S, "FAST", None)
    return bool(v is not None and v.get())


# What a request may show for the second or two it takes to get the new copy, and how old that may be:
# news and daily bars carry their own dates, so days are fine. Lists that show today's move must be from the same trading day.
FAST_LONG = {"news", "daily", "tapenews", "bsky"}
FAST_DAY = {"c1", "heat2", "scr"}


def bars_from(now=None):
    """When (unix time) the trading day started that the last daily bar belongs to: this morning's open once US stocks have opened,
    otherwise the open of the last trading day before."""
    now = now or et_now()
    d = now.date()
    if not (_trading_day(d) and (now.hour, now.minute) >= (9, 30)):
        d -= dt.timedelta(days=1)
        while not _trading_day(d):
            d -= dt.timedelta(days=1)
    return dt.datetime.combine(d, dt.time(9, 30), tzinfo=now.tzinfo).timestamp()


def _fast_ok(t0, ttl, key=None):
    """May this request show the last copy (fetched at t0) while the new one is on its way?
    Live prices: up to 30 minutes old while US stocks trade, over the weekend when they do not. Slow-moving data: days."""
    if not _fast_on():
        return False
    age = time.time() - t0
    kind = key[0] if isinstance(key, tuple) and key else None
    if ttl > 1800:
        return age < ttl + 10 * 86400
    if kind in FAST_DAY:
        return t0 >= bars_from()
    if ttl > 300 or kind in FAST_LONG:
        return age < 4 * 86400
    return age < (1800 if market_session() in ("open", "pre", "post") else 3 * 86400)


def _peek(key):
    """The newest saved copy of a lookup as (time, value), from this process or any other, however old. Fetches nothing."""
    hit = S.CACHE.get(key)
    h = _hot_get(key)
    if h and (not hit or h[0] > hit[0]):
        hit = _mem_put(key, h)
    return hit


class Half(Exception):
    """An answer with nothing in it, or with a part missing. An older whole copy is better than this one. Without one it is used, for keep seconds
    (None: as long as any other answer)."""

    def __init__(self, val, keep=None):
        super().__init__("an empty or incomplete answer")
        self.val, self.keep = val, keep


def _blank(v):
    """Nothing in it: None, an empty text, list or table, or a dict of only such things. A zero is something."""
    if v is None or (isinstance(v, (str, list, tuple, set)) and not v):
        return True
    if isinstance(v, dict):
        return all(_blank(x) for x in v.values())
    return bool(getattr(v, "empty", False))


def _run(f):
    """Run a real fetch: (value, when the oldest numbers in it are from if a source did not answer, else None). Raises Half for an empty answer."""
    if not hasattr(S, "ASOF"):
        return _solid(f), None
    outer, box, t0 = S.ASOF.get(), {}, time.time()
    tok = S.ASOF.set(box)
    try:
        val = _solid(f)
    finally:
        S.ASOF.reset(tok)
        if outer is not None and box.get("t"):
            _note_age(box["t"], 0, stale=bool(box.get("stale")))
    if _blank(val):
        failed = src_failed_since(t0)
        if failed and isinstance(val, dict) and val:  # every part of the page came back empty while a source was failing: that is not "there is none"
            raise RuntimeError("The source for this page is not answering right now. Try again in a few minutes.")
        raise Half(val, 60 if failed else None)
    return val, box.get("t") if box.get("stale") else None


def _solid(f):
    """Run a real fetch. Lookups inside it never take old copies, or old numbers would be saved as new ones."""
    v = getattr(S, "FAST", None)
    if v is None or not v.get():
        return f()
    tok = v.set(False)
    try:
        return f()
    finally:
        v.reset(tok)


# Hosted site: several worker processes plus the background jobs. Each has its own memory, so without this every worker
# fetched the same prices again and the warm-up done by the jobs process helped nobody. Fresh answers are also written here.
HOT = DATA / "hot"
HOT_SKIP = {"portopt"}  # one person's own numbers (older versions): no reason to share


def _hot_path(key):
    return HOT / (hashlib.sha1(repr(key).encode()).hexdigest() + ".pkl")


def _hot_get(key):
    """(time fetched, value, maybe the age of old numbers in it) saved by any worker, or None."""
    if not hosted():
        return None
    try:
        with open(_hot_path(key), "rb") as fh:
            return tuple(pickle.load(fh))
    except Exception:
        return None


HOT_BIG = {"storemx"}  # shared although it is big: building it takes far more memory than reading it


def _hot_put(key, t0, val, since=None):
    if not hosted() or (isinstance(key, tuple) and key and key[0] in HOT_SKIP):
        return
    try:
        raw = pickle.dumps((t0, val, since) if since else (t0, val), protocol=5)
        if len(raw) > (40_000_000 if key[0] in HOT_BIG else 4_000_000):
            return
        HOT.mkdir(parents=True, exist_ok=True)
        p_ = _hot_path(key)
        tmp = p_.with_name(f"{p_.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, p_)
    except Exception:
        pass


# One download for the whole server: the web workers and the jobs process leave a small marker file while they fetch something,
# so the others wait for that copy instead of asking the source for the same thing at the same moment.
def _busy(key):
    return _hot_path(key).with_suffix(".busy")


def _claim(key, life=25):
    """True when this process may fetch key now, False when another process started on it less than `life` seconds ago."""
    if not hosted():
        return True
    p_ = _busy(key)
    try:
        HOT.mkdir(parents=True, exist_ok=True)
        os.close(os.open(p_, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        try:
            if time.time() - p_.stat().st_mtime > life:  # whoever left it is gone or very slow
                os.utime(p_)
                return True
            return False
        except OSError:
            return True
    except OSError:
        return True


def _unclaim(key):
    if hosted():
        try:
            _busy(key).unlink(missing_ok=True)
        except OSError:
            pass


def _elsewhere(key, since, until, path=None):
    """Another process is fetching key: wait for its copy (newer than since) until the time `until`. None when it did not come."""
    def look():
        if path is None:
            return _hot_get(key)
        try:
            j = json.loads(path.read_text(encoding="utf-8"))
            return j["t"], j["v"], j.get("o")
        except Exception:
            return None
    nap = 0.04
    while True:
        gone = not _busy(key).exists()  # looked at before the copy: a copy is always written before its marker goes
        h = look()
        if h and h[0] > since:
            return h
        if gone or time.time() > until:
            return None
        time.sleep(nap)
        nap = min(0.25, nap * 1.3)


def hot_clean(max_age=10 * 86400, keep=30000, folder=None, most=2_000_000_000):
    """Drop shared copies nobody has refreshed in ten days, and the oldest ones when there are too many or they take too much room (background jobs)."""
    folder = folder or HOT
    if not folder.exists():
        return 0
    now, n, left = time.time(), 0, []
    for e in os.scandir(folder):
        try:
            st = e.stat()
            if now - st.st_mtime > max_age:
                os.unlink(e.path)
                n += 1
            else:
                left.append((st.st_mtime, st.st_size, e.path))
        except OSError:
            pass
    files, size = len(left), sum(x[1] for x in left)
    for _m, b_, p_ in sorted(left):
        if files <= keep and size <= most:
            break
        try:
            os.unlink(p_)
            n, files, size = n + 1, files - 1, size - b_
        except OSError:
            pass
    return n


def _klock(key):
    """The lock for one cache key, so many people asking for the same thing cause one fetch."""
    kl = getattr(S, "KEYLOCKS", None)
    if kl is None:
        return threading.Lock()
    with S.KEYLOCKS_GUARD:
        lk = kl.setdefault(key, threading.Lock())
        if len(kl) > 20000:
            for k_ in list(kl)[:5000]:
                if not kl[k_].locked():
                    kl.pop(k_, None)
            lk = kl.setdefault(key, lk)
    return lk


_FAILED = {}  # key -> (when, the error)
FAIL_REST = 20  # seconds a source that just failed is left alone
WAIT_OLD, WAIT_NEW = 6, 25  # seconds to wait for someone else's download: with an older copy at hand, without one


def _failed(key):
    """The error this lookup gave moments ago, if it did. Without this, everyone waiting for a source that is down would try it
    again one after another, each for the full timeout, until no request could get through at all."""
    x = _FAILED.get(key)
    if x and time.time() - x[0] < x[2]:
        return x[1]
    return None


def _note_failed(key, e, rest=FAIL_REST):
    if len(_FAILED) > 3000:
        _FAILED.clear()
    _FAILED[key] = (time.time(), e, rest)


RUNNING = {}  # thread that works on a page -> is it waiting for a source right now (the web server adds and removes the threads)
WAITING_MOST = int(os.environ.get("RT_WAITING_MOST", "").strip() or 45)  # of the 80 threads of a worker


def crowded():
    """Are so many pages waiting for sources already that one more would leave no thread for the pages that are ready at once?
    Never for a page that waits already, and background work does not count and is not held up."""
    return RUNNING.get(threading.get_ident()) is False and sum(list(RUNNING.values())) >= WAITING_MOST


def _wait_on():
    """This page starts to wait. Gives True when it did not wait before, for _wait_off."""
    me = threading.get_ident()
    if RUNNING.get(me) is not False:
        return False
    RUNNING[me] = True
    return True


def _wait_off(mine):
    if mine:
        RUNNING[threading.get_ident()] = False


def _held(f, *a):
    mine = _wait_on()
    try:
        return f(*a)
    finally:
        _wait_off(mine)


CROWD = "Many pages are waiting for slow sources right now. Try again in a minute."


# ---- which sources answer. Every outside request passes one of the two hooks below (requests, and Yahoo's own library in _yf), so the site can say
# "Yahoo Finance has not answered since 10:42" and the owner sees it on STATS. Shared by all processes in data/sources.json.
SOURCES = (("yahoo", "Yahoo Finance"), ("sec.gov", "The SEC"), ("treasury", "The US Treasury"), ("stlouisfed", "FRED"), ("newyorkfed", "The New York Fed"), ("federalreserve", "The Federal Reserve"),
           ("bls.gov", "The BLS"), ("cftc.gov", "The CFTC"), ("finra.org", "FINRA"), ("eia.gov", "The EIA"), ("frankfurter", "Frankfurter"), ("nasdaqtrader", "Nasdaq Trader"), ("polymarket", "Polymarket"),
           ("gdelt", "GDELT"), ("bsky", "Bluesky"), ("ntfy.sh", "ntfy (phone alerts)"), ("discord", "Discord"))
_SRC, _SRC_LOCK, _SRC_SEEN = {}, threading.Lock(), {"at": 0.0, "d": {}}


def src_note(name, ok, why=""):
    """One answer (or none) from a source. Written down at most every 15 seconds, or every minute while all is well."""
    now = time.time()
    with _SRC_LOCK:
        x = _SRC.setdefault(name, {"ok": 0.0, "last": 0.0, "wrote": 0.0, "was": None})
        x["ok" if ok else "last"] = now
        if now - x["wrote"] < (2 if x["was"] != ok else 60 if ok else 15):
            return
        x["wrote"], x["was"] = now, ok
    if not hosted():  # one person, one process: nothing to tell anybody, and on Windows the lock below may be taken already
        return
    try:
        with glock("sources"):
            d = _gread("sources.json", {})
            v = d.setdefault(name, {})
            if ok:
                v["ok"] = now
            else:
                if v.get("bad", 0) <= v.get("ok", 0):
                    v["bad"] = now  # the first failure after the last good answer
                v["last"], v["why"] = now, str(why)[:60]
            wjson(DATA / "sources.json", d)
    except Exception:
        pass


def src_failed_since(t0, name=None):
    """Did a source (or this one) fail this process since then?"""
    return any(x["last"] >= t0 for n_, x in list(_SRC.items()) if name in (None, n_))


def src_all():
    if time.time() - _SRC_SEEN["at"] > 5:
        _SRC_SEEN.update(at=time.time(), d=_gread("sources.json", {}))
    return _SRC_SEEN["d"]


def source_down(name="Yahoo Finance"):
    """Since when it has not answered (unix time), or None. A failure or two is no outage: two minutes without one good answer are."""
    v, now = src_all().get(name) or {}, time.time()
    b = v.get("bad", 0)
    return b if b > v.get("ok", 0) and now - b > 120 and now - v.get("last", 0) < 1800 else None


PAGE_SOURCE = {**dict.fromkeys(("cf", "txt", "diff", "own", "funds", "screen", "ibuy", "feed", "srch", "sqz", "ipo"), "The SEC"), **dict.fromkeys(("ycrv", "auc", "tsy"), "The US Treasury"),
               "cot": "The CFTC", "eco": "FRED", "odds": "Polymarket", "world": "GDELT", "follow": "Bluesky", "fx": "Frankfurter", "energy": "The EIA"}


def down_words(page):
    """The one plain line for members when the source of a page is down, or ""."""
    name = PAGE_SOURCE.get(page, "Yahoo Finance")
    t0 = source_down(name)
    if not t0:
        return ""
    from zoneinfo import ZoneInfo
    a, b = dt.datetime.fromtimestamp(t0, ZoneInfo("America/New_York")), et_now()
    return f"{name} has not answered since {'' if a.date() == b.date() else a.strftime('%a ')}{a.strftime('%I:%M %p').lstrip('0').lower()} New York time."


def _hook_requests():
    real = requests.Session.send
    if getattr(real, "rt_src", False):
        return

    def send(self, request, **kw):
        host = str(request.url).split("/")[2:3]
        name = next((n_ for k_, n_ in SOURCES if host and k_ in host[0]), None)
        try:
            r_ = real(self, request, **kw)
        except Exception as e:
            if name:
                src_note(name, False, type(e).__name__)
            raise
        if name and not (r_.status_code == 403 and "/daily-index/" in str(request.url)):  # how the SEC says that there is no list for that day
            bad_ = r_.status_code == 429 or r_.status_code >= 500 or (r_.status_code == 403 and name == "The SEC")
            src_note(name, not bad_, r_.status_code)
        return r_
    send.rt_src = True
    requests.Session.send = send


_hook_requests()


def cached(key, ttl, f, disk=False, swr=0):
    """Shared cache: every user asking for the same key within ttl seconds gets one fetch.
    If the source fails, serve the last good value (up to a day old for fast data) and mark the page as stale."""
    now = time.time()
    hit = S.CACHE.get(key)
    if hit and now - hit[0] < ttl:
        _note_hit(hit, ttl)
        return hit[1]
    path = DATA / "cache" / (hashlib.sha1(repr(key).encode()).hexdigest() + ".json") if disk else None
    if path is not None and path.exists():
        try:
            j = json.loads(path.read_text(encoding="utf-8"))
            e = (j["t"], j["v"], j.get("o"))
            if now - j["t"] < ttl:
                S.CACHE[key] = e
                if e[2]:
                    _note_hit(e, ttl)
                return j["v"]
            if not hit:
                hit = e
        except Exception:
            pass
    elif path is None:
        h = _hot_get(key)  # another worker or the jobs process may have it already
        if h and (not hit or h[0] > hit[0]):
            hit = _mem_put(key, h)
            if now - h[0] < ttl:
                _note_hit(h, ttl)
                return h[1]
    if swr and hit and now - hit[0] < ttl + swr:
        # stale-while-refresh: answer at once with the last copy, fetch the new one in the background
        _refresh_bg(key, f, path, ttl)
        if _fast_on():
            _note_old()
        if len(hit) > 2 and hit[2]:
            _note_hit(hit, ttl)
        return hit[1]
    if hit and _fast_ok(hit[0], ttl, key):  # the page said it will ask again, so it can have the last copy right now
        _refresh_bg(key, f, path, ttl)
        _note_hit(hit, ttl)
        _note_old()
        return hit[1]
    usable = lambda o: o is not None and now - o[0] < max(ttl * 30, 6 * 3600)
    aged = lambda o: (o[2] if len(o) > 2 and o[2] else o[0])
    if crowded():
        if usable(hit):
            _note_age(aged(hit), ttl, stale=True)
            return hit[1]
        raise RuntimeError(CROWD)
    lk, mine = _klock(key), _wait_on()
    if not lk.acquire(timeout=WAIT_OLD if usable(hit) else WAIT_NEW):  # someone else has been downloading this for a while
        _wait_off(mine)
        hit = S.CACHE.get(key) or hit
        if usable(hit):
            _note_age(aged(hit), ttl, stale=True)
            return hit[1]
        raise RuntimeError("The source for this page is slow right now. Try again in a moment.")
    try:
        hit2 = S.CACHE.get(key)
        if hit2 and time.time() - hit2[0] < ttl:  # someone else fetched it while we waited
            _note_hit(hit2, ttl)
            return hit2[1]
        err, since, keep = _failed(key), None, None
        if err is None:
            if not _claim(key):
                h = _elsewhere(key, time.time() - ttl, time.time() + 12, path)
                if h:
                    _mem_put(key, h)
                    _note_hit(h, ttl)
                    return h[1]
            try:
                val, since = _run(f)
            except Half as e:
                old = hit2 or hit
                if usable(old) and not _blank(old[1]):  # what we have is better. Look again in ten minutes, or soon for what changes fast
                    err = e
                    _note_failed(key, e, 600 if ttl > 600 else FAIL_REST)
                    _unclaim(key)
                else:
                    val, keep = e.val, e.keep
            except Exception as e:
                err = e
                _note_failed(key, e)
                _unclaim(key)
        if err is not None:
            old = hit2 or hit
            if usable(old):
                _note_age(aged(old), ttl, stale=True)
                return old[1]
            if isinstance(err, Half):
                return err.val
            raise err
        now = _cache_put(key, val, path, since, max(0, ttl - keep) if keep is not None else 0)
        _unclaim(key)
        if not since and not _blank(val):  # with since _run has said so already, and nothing has no age
            _note_age(now, ttl)
        return val
    finally:
        lk.release()
        _wait_off(mine)


def _mem_put(key, entry):
    cap = int(os.environ.get("RT_CACHE_ITEMS", "2500") or 2500)  # per worker; lower = less memory, more refetching
    if len(S.CACHE) > cap:
        for k_, _v in sorted(list(S.CACHE.items()), key=lambda kv: kv[1][0])[:cap // 3]:
            S.CACHE.pop(k_, None)
    S.CACHE[key] = entry
    return entry


BLANK_STAYS_HERE = {"earn", "erndates", "splits", "peers2", "scoreinc2", "etfh", "etfh2"}  # one file per stock: an empty one is not worth a file, or made-up tickers fill the disk


def _cache_put(key, val, path=None, since=None, less=0):
    """since: see _note_hit. less: this many seconds of its life are taken off, for an answer that should be asked again soon."""
    now = time.time()
    _mem_put(key, (now - less, val, since) if since else (now - less, val))
    if path is not None:
        try:
            if key[0] in BLANK_STAYS_HERE and _blank(val):
                return now
            path.parent.mkdir(parents=True, exist_ok=True)
            wjson(path, {"t": now - less, "v": val, **({"o": since} if since else {})})
        except Exception:
            pass
    else:
        _hot_put(key, now - less, val, since)
    return now


def _saved_copy(key, path):
    """The newest copy of a lookup from memory, or from disk when it lives there."""
    h = S.CACHE.get(key)
    if h or path is None:
        return h
    try:
        j = json.loads(path.read_text(encoding="utf-8"))
        return j["t"], j["v"], j.get("o")
    except Exception:
        return None


_REFRESHING = set()
_REFRESHING_LOCK = threading.Lock()


def _bg(name, f):
    """Run f once in the background (skipped if the same work is already running). Keeps the signed-in user, never takes old copies."""
    with _REFRESHING_LOCK:
        if name in _REFRESHING:
            return
        _REFRESHING.add(name)
    import contextvars

    def go():
        try:
            v = getattr(S, "FAST", None)
            if v is not None:
                v.set(False)
            if hasattr(S, "ASOF"):
                S.ASOF.set(None)
            f()
        except Exception as e:
            try:
                loop_log(f"refresh {str(name)[:60]}", e)
            except Exception:
                pass
        finally:
            with _REFRESHING_LOCK:
                _REFRESHING.discard(name)
    ctx = contextvars.copy_context()
    threading.Thread(target=lambda: ctx.run(go), daemon=True).start()


def ahead(name, f):
    """Start a lookup the page is about to need, side by side with the one it needs first. f must go through cached(), info() or
    closes(): the page then asks for the same thing and gets the one answer. A failure here is silent, the page's own call reports it."""
    def go():
        try:
            f()
        except Exception:
            pass
    _bg(("ahead",) + (name if isinstance(name, tuple) else (name,)), go)


def pmap(f, items, n=6, wait=None):
    """f over items, n at a time, answers in order. Unlike a plain pool the threads know who is asking and whether the last copy will do.
    With wait (seconds), a page that is going to ask again anyway takes what came back in that time, None for the others, and gets
    those with its second request: they keep loading behind it. f must keep its answers in cached() or info() for that to help."""
    import contextvars
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as Late
    todo = [(contextvars.copy_context(), x) for x in items]
    if not (wait and _fast_on()):
        with ThreadPoolExecutor(n) as ex:
            return list(ex.map(lambda p_: p_[0].run(f, p_[1]), todo))
    ex, until, out = ThreadPoolExecutor(n), time.time() + wait, []
    for j in [ex.submit(c_.run, f, x) for c_, x in todo]:
        try:
            out.append(j.result(timeout=max(0, until - time.time())))
        except Late:
            out.append(None)
            _note_old()
    ex.shutdown(wait=False)
    return out


def _refresh_bg(key, f, path, ttl=0):
    def go():
        with _klock(key):  # anyone who asks for the new copy meanwhile waits for this one instead of fetching it twice
            h = S.CACHE.get(key)
            if (h and ttl and time.time() - h[0] < ttl) or _failed(key) or not _claim(key):
                return
            try:
                v, since = _run(f)
                _cache_put(key, v, path, since)
            except Half as e:
                old = _saved_copy(key, path)
                if old and not _blank(old[1]):
                    _note_failed(key, e, 600 if ttl > 600 else FAIL_REST)
                else:
                    _cache_put(key, e.val, path, None, max(0, ttl - e.keep) if e.keep is not None else 0)
            except Exception as e:
                _note_failed(key, e)
                raise
            finally:
                _unclaim(key)
    _bg(key, go)


import re as _re
TICKER_RE = _re.compile(r"[A-Z0-9.\-^=&/]{1,20}")


def own_read(path, default):
    """A file that is read, changed and written again. Only a missing file means that there is nothing yet: one that cannot be read is something else,
    and whoever saved after that would wipe it."""
    try:
        v = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        if default is not None and type(v) is not type(default):
            raise ValueError("not what belongs there")
        return v
    except FileNotFoundError:
        return default
    except Exception as e:
        loop_log(f"own file {pathlib.Path(path).name}", RuntimeError(type(e).__name__))
        raise RuntimeError("Your saved data cannot be read right now, so nothing was changed. Try again in a few minutes.") from None


def wjson(path, obj, **kw):
    """Write JSON so another worker never reads a half-written file."""
    path = pathlib.Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(obj, **kw), encoding="utf-8")
    os.replace(tmp, path)


import contextlib as _ctx


@_ctx.contextmanager
def ulock(name="alerts"):
    """Lock one user's file across all workers (no effect on other users)."""
    try:
        import fcntl
    except ImportError:  # Windows PC: one process, the shared lock is enough
        with S.LOCK:
            yield
        return
    with open(udir() / f".{name}.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def T(t):
    t = (t or "").upper().strip()
    if not t:
        raise ValueError("Type a ticker first, for example AAPL DES")
    if not TICKER_RE.fullmatch(t):
        raise ValueError("That does not look like a ticker. Use letters and numbers, for example AAPL or BRK-B.")
    return t


def args(a):
    return [x for x in str(a or "").upper().split() if x]


def num(x):
    try:
        x = float(x)
        return None if math.isnan(x) or math.isinf(x) else x
    except Exception:
        return None


def pct(x):
    x = num(x)
    return None if x is None else x * 100


def kpi(k, v, fmt="num2"):
    return {"k": k, "v": v, "fmt": fmt}


def table(rows, cols, title="", **kw):
    return {"type": "table", "title": title, "cols": [dict(zip(("k", "label", "fmt"), c)) for c in cols], "rows": rows, **kw}


def chart(traces, layout=None, h=380, title=""):
    return {"type": "chart", "title": title, "traces": traces, "layout": layout or {}, "h": h}


def grid(*blocks):
    return {"type": "grid", "blocks": [b for b in blocks if b]}


def form(cmd, fields, button="Go", label=""):
    """A small input row. cmd is a command template such as '{t} DCF {r} {gt}'."""
    return {"type": "form", "cmd": cmd, "button": button, "label": label,
            "fields": [dict(zip(("k", "label", "v"), f)) for f in fields]}


def df_table(df, title="", fmts=None, rename=None, max_rows=60, index=False):
    """Turn any DataFrame into a table block, guessing formats."""
    if df is None or len(df) == 0:
        return {"type": "text", "title": title, "text": "No data."}
    df = df.copy()
    if index:
        df = df.reset_index()
    df = df.head(max_rows)
    empty = [c for c in df.columns if df[c].map(lambda v: v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and not v.strip())).all()]
    if empty and len(empty) < len(df.columns):
        df = df.drop(columns=empty)
    fmts = fmts or {}
    rename = rename or {}
    cols, keys = [], []
    for c in df.columns:
        k = str(c)
        keys.append(k)
        s = df[c]
        if k in fmts:
            f = fmts[k]
        elif pd.api.types.is_datetime64_any_dtype(s):
            f = "date"
        elif pd.api.types.is_numeric_dtype(s):
            mx = s.abs().max()
            f = "big" if (mx is not None and not pd.isna(mx) and mx >= 1e6) else "num2"
        else:
            f = "text"
        cols.append((k, rename.get(k, k), f))
    df.columns = keys
    return table(df.to_dict("records"), cols, title)


YAHOO_WAIT = float(os.environ.get("RT_YAHOO_WAIT", "").strip() or 8)  # seconds (the jobs process allows itself more, see jobs.py)


def _yf():
    """Our Yahoo library, told to give up on a request after YAHOO_WAIT seconds. By itself it waits up to 30, so one request that got
    stuck held up a whole page, and everyone else who was waiting for the same page."""
    import yfinance as yf
    try:
        from yfinance.data import YfData
        real = YfData._make_request
        if not getattr(real, "rt_wait", False):
            def ask(self, *a_, **k_):
                k_["timeout"] = min(num(k_.get("timeout")) or 30, YAHOO_WAIT)
                try:
                    r_ = real(self, *a_, **k_)
                except Exception as e:
                    src_note("Yahoo Finance", False, type(e).__name__)
                    _note_limit(e)  # noted here, because downloads of many stocks keep a refusal to themselves
                    raise
                c_ = num(getattr(r_, "status_code", None)) or 200
                src_note("Yahoo Finance", c_ != 429 and c_ < 500, int(c_))
                return r_
            ask.rt_wait = True
            YfData._make_request = ask
    except Exception:
        pass  # another version of the library: it keeps its own limit
    return yf


def yft(t):
    return _yf().Ticker(t)


def info(t):
    """Yahoo's company summary. Yahoo sometimes returns a thinned-out answer, so keep the last full one on disk and fill gaps from it."""
    key = ("info2", t)
    now = time.time()
    hit = S.CACHE.get(key)
    if hit and now - hit[0] < hit[2]:
        return hit[1]
    h = _hot_get(key)  # saved as (time, (summary, seconds it stays good))
    if h and (not hit or h[0] > hit[0]):
        hit = _mem_put(key, (h[0], h[1][0], h[1][1]))
        if now - hit[0] < hit[2]:
            return hit[1]
    if hit and _fast_ok(hit[0], 900):
        _bg(key, lambda: _info_load(t))
        _note_old()
        return hit[1] if hit[0] >= bars_from() else {**hit[1], **INFO_DAY}
    if _fast_on():
        d = _info_disk(t)
        if d:
            _bg(key, lambda: _info_load(t))
            _note_old()
            return d
    return _solid(lambda: _info_load(t))


INFO_DAY = {k_: None for k_ in ("postMarketPrice", "preMarketPrice", "regularMarketVolume", "volume", "dayHigh", "dayLow", "regularMarketOpen", "regularMarketDayHigh",
                                "regularMarketDayLow", "regularMarketPreviousClose", "regularMarketChangePercent", "regularMarketChange", "currentPrice", "regularMarketPrice",
                                "previousClose", "open", "bid", "ask", "regularMarketTime", "postMarketTime", "preMarketTime", "postMarketChange", "postMarketChangePercent",
                                "preMarketChange", "preMarketChangePercent")}  # about one day only


def no_answer(e):
    """Go on when a stock simply has no such data. Stop when Yahoo refused or did not answer: that is not "there is none"."""
    if _note_limit(e) or isinstance(e, (TimeoutError, ConnectionError)) or re.search(r"Timeout|Connect|DNS|SSL", type(e).__name__):
        raise RuntimeError("Yahoo Finance is not answering right now. Try again in a few minutes.") from None


def _info_path(t):
    return DATA / "cache" / ("info_" + hashlib.sha1(t.encode()).hexdigest()[:16] + ".json")


def _info_disk(t, days=10):
    """The last full summary saved for this stock, if it is not older than that. Its prices are blanked: only the slow numbers are used."""
    try:
        p_ = _info_path(t)
        if time.time() - p_.stat().st_mtime > days * 86400:
            return None
        d = json.loads(p_.read_text(encoding="utf-8"))
        return {**d, **INFO_DAY}
    except Exception:
        return None


def _info_load(t):
    if crowded():
        d = _info_disk(t)
        if d:
            return d
        raise RuntimeError(CROWD)
    return _held(_info_take, t)


def _info_take(t):
    key = ("info2", t)
    with _klock(key):
        hit = S.CACHE.get(key)
        if hit and time.time() - hit[0] < hit[2]:  # someone else fetched it while we waited
            return hit[1]
        if not _claim(key):
            h = _elsewhere(key, time.time() - 900, time.time() + 10)
            if h:
                return _mem_put(key, (h[0], h[1][0], h[1][1]))[1]
        try:
            return _info_fetch(t)
        finally:
            _unclaim(key)


def _info_fetch(t):
    key, now = ("info2", t), time.time()
    path = _info_path(t)

    def fetch():
        d = yft(t).info or {}
        return {k: v for k, v in d.items() if isinstance(v, (str, int, float, bool)) or v is None}

    def full(d):
        return bool(d.get("marketCap")) and sum(1 for k in ("profitMargins", "totalRevenue", "trailingPE", "enterpriseValue", "sector") if d.get(k) is not None) >= 3
    try:
        d = fetch()
    except Exception:
        d = {}
    is_equity = (d.get("quoteType") or "EQUITY") == "EQUITY"
    if is_equity and not full(d):
        time.sleep(0.6)
        try:
            d2 = fetch()
            if full(d2) or len(d2) > len(d):
                d = d2
        except Exception:
            pass
    ttl = 900
    if is_equity and not full(d):
        ttl = 45
        d = {**(_info_disk(t, days=30) or {}), **{k: v for k, v in d.items() if v is not None}}  # never a price of another day, see INFO_DAY
    elif d:
        try:
            wjson(path, d)
        except Exception:
            pass
    _mem_put(key, (now, d, ttl))
    _hot_put(key, now, (d, ttl))
    return d


def obb_call(f, timeout=12):
    """Run an OpenBB call with a timeout so it can never stall a panel."""
    if not (S.OBB["ready"] and S.OBB["enabled"]):
        raise RuntimeError("OpenBB not loaded yet")
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FT
    if S.OBB["pool"] is None:
        S.OBB["pool"] = ThreadPoolExecutor(max_workers=2)
    fut = S.OBB["pool"].submit(f)
    try:
        return fut.result(timeout=timeout)
    except FT:
        S.OBB["enabled"] = False
        raise RuntimeError("OpenBB timed out, switched to direct sources")


def daily(t, years=5):
    """Daily OHLCV, OpenBB (yfinance provider) first, yfinance direct as fallback. Returns (df, source)."""
    def load():
        src, df = "yfinance", None
        try:
            if not (S.OBB["ready"] and S.OBB["enabled"]):
                raise RuntimeError("OpenBB is not in use here")  # never load it on the spot: that takes up to a minute
            from openbb import obb
            start = (dt.date.today() - dt.timedelta(days=int(365.25 * years) + 5)).isoformat()
            df = obb_call(lambda: obb.equity.price.historical(t, start_date=start, provider="yfinance").to_df())
            df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
            df.index = pd.to_datetime(df.index)
            src = "OpenBB (yfinance provider)"
            if df.empty:
                df = None
        except Exception:
            df = None
        if df is None:
            try:
                df = yft(t).history(period=f"{years}y", interval="1d", auto_adjust=False).rename(columns=str.lower)
                df = df[["open", "high", "low", "close", "volume"]]
                df.index = pd.to_datetime(df.index).tz_localize(None)
                src = "yfinance"
            except Exception:
                df = None
        if df is not None:
            df = df.dropna(subset=["close"])
        if df is None or df.empty:
            st = store_daily(t, years)  # Yahoo failed: use our own nightly price store
            if st is not None and not st.empty:
                _note_age(close_ts(st.index[-1]), 120, stale=True)
                return st, "the terminal's own end-of-day price store (Yahoo was not answering)"
            raise ValueError(f"No price data for {t}")
        return df, src
    key = ("daily", t, years)
    if _fast_on() and not _peek(key):
        st = _store_quick(t, years)
        if st is not None:
            _refresh_bg(key, load, None, 120)
            _note_old()
            return st, "the terminal's own end-of-day prices, newer ones are loading"
    return cached(key, 120, load)


def close_ts(day):
    """When US stocks closed on that day (unix time): the moment a daily bar is from. Now, for a day that is still going on."""
    return min(time.time(), dt.datetime.combine(pd.Timestamp(day).date(), dt.time(16, 0), tzinfo=et_now().tzinfo).timestamp())


def known_close(t):
    """(price, when it is from) of the last price we have without asking anybody, or None."""
    best = None
    for key in (("quote", t), ("c1", t, "1y")):
        h = _peek(key)
        v = None if not h else num((h[1] or {}).get("last")) if key[0] == "quote" else num(h[1].iloc[-1]) if len(h[1]) else None
        if v and time.time() - h[0] < 10 * 86400:
            at = h[2] if len(h) > 2 and h[2] else h[0]
            if not best or at > best[1]:
                best = (v, at)
    st = store_daily(t, 0.3)
    if st is not None and len(st) and (not best or close_ts(st.index[-1]) > best[1]):
        best = (float(st["close"].iloc[-1]), close_ts(st.index[-1]))
    return best


def _store_quick(t, years=5, days=6):
    """Our nightly bars for one stock when they are recent and look whole, or None."""
    st = store_daily(t, years)
    if st is None or len(st) < 40 or (dt.date.today() - st.index[-1].date()).days > days:
        return None
    c = st["close"]
    if float((c / c.shift(1) - 1).abs().max()) > 0.6:  # a split that is not worked in yet, or a broken row
        return None
    return st


# ------------------------------------------------------------------ end-of-day price store (our own copy, so Yahoo outages do not take the site down)
STORE_DB = DATA / "prices.sqlite"
STORE_CORE = ["SPY", "QQQ", "DIA", "IWM", "TLT", "GLD", "SLV", "USO", "UNG", "HYG", "LQD", "EEM", "EFA", "VNQ", "SMH", "XBI", "ARKK", "KRE", "XHB",
              "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "BRK-B", "JPM", "V", "MA", "UNH", "XOM", "LLY", "COST", "WMT", "HD",
              "NFLX", "AMD", "PLTR", "COIN", "MSTR", "INTC", "BA", "DIS", "NKE", "PYPL", "SOFI", "HOOD", "ASTS", "RKLB", "SMCI", "ORCL", "CRM", "ADBE"]
FIVE = ("NVDA", "ASTS", "SPCX", "CEG", "HOOD", "RKLB", "ANT")  # stocks whose five-minute prices are kept too, also while the market is open (rt_keep.py)
STORE_FUNDS = set(STORE_CORE[:STORE_CORE.index("AAPL")])  # the first ones in that list are funds, from AAPL on it is companies
_STORE = {"busy": False, "last_try": 0.0}


def _store_conn():
    import sqlite3
    STORE_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(STORE_DB, timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS bars (t TEXT, d TEXT, o REAL, h REAL, l REAL, c REAL, v REAL, PRIMARY KEY (t, d))")
    c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    return c


def store_daily(t, years=5):
    """Our stored daily bars for one ticker, or None."""
    if not STORE_DB.exists():
        return None
    try:
        c = _store_conn()
        since = (dt.date.today() - dt.timedelta(days=int(365.25 * years) + 5)).isoformat()
        rows = c.execute("SELECT d, o, h, l, c, v FROM bars WHERE t=? AND d>=? ORDER BY d", (t.upper(), since)).fetchall()
        c.close()
    except Exception:
        return None
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"]).set_index("date")
    df.index = pd.to_datetime(df.index)
    return df


def store_universe():
    """What the nightly job saves: core list, market overview, every user's watchlists and portfolio, and the largest companies from the screener."""
    names = list(STORE_CORE) + list(FIVE) + [x for v in MKT_GROUPS.values() for x in v] + list(WL_DEFAULT)
    ud = DATA / "users"
    for f in list(ud.glob("*/watchlists.json")) if ud.exists() else []:
        try:
            names += [x for v in json.loads(f.read_text(encoding="utf-8")).get("lists", {}).values() for x in v]
        except Exception:
            pass
    for f in list(ud.glob("*/portfolio.csv")) if ud.exists() else []:
        try:
            names += [str(x).upper().strip() for x in pd.read_csv(f, comment="#")["ticker"].tolist()]
        except Exception:
            pass
    try:
        if has_identity():
            big = sorted(screen_base(), key=lambda r: -(r[2] or 0))[:1500]
            names += [r[0] for r in big]
    except Exception:
        pass
    return [x for x in dict.fromkeys(n.upper() for n in names if n and len(n) <= 12)]


def store_update(force=False, batch=40, pause=3.0):
    """Download recent daily bars for the whole universe in small batches and save them. Runs nightly in the background.
    After a stock split Yahoo's past prices change, so a stock whose saved closes no longer match gets its five years again."""
    yf = _yf()
    c = _store_conn()
    fresh_ = (dt.date.today() - dt.timedelta(days=24)).isoformat()  # not updated for that long: a month of new bars would leave a hole
    have = {r[0] for r in c.execute("SELECT t, MAX(d) FROM bars GROUP BY t") if r[1] >= fresh_}
    uni = store_universe()
    done, failed, again = 0, 0, store_jumps(c)

    def get(group, period, whole=False):
        nonlocal done, failed
        try:
            df = yf.download(group, period=period, interval="1d", auto_adjust=False, progress=False, threads=True, group_by="ticker")
        except Exception as e:
            loop_log("price store", e)
            failed += len(group)
            return
        for x in group:
            try:
                sub = df[x] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.rename(columns=str.lower).dropna(subset=["close"])
                if sub.empty:
                    failed += 1
                    continue
                rows = [(x, pd.Timestamp(d_).strftime("%Y-%m-%d"), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r.get("volume") or 0))
                        for d_, r in sub.iterrows()]
                if not whole and _store_moved(c, x, rows):
                    again.append(x)
                    continue
                if whole:
                    c.execute("DELETE FROM bars WHERE t=?", (x,))
                c.executemany("INSERT OR REPLACE INTO bars VALUES (?,?,?,?,?,?,?)", rows)
                done += 1
            except Exception:
                failed += 1
        c.commit()

    for i in range(0, len(uni), batch):
        chunk = uni[i:i + batch]
        for group, period in (([x for x in chunk if x not in have], "5y"), ([x for x in chunk if x in have], "1mo")):
            if group:
                get(group, period)
        if not done and failed >= 3 * batch:  # not one of the first hundred came: Yahoo refuses, more requests only make that last longer
            break
        time.sleep(pause)
    good = done >= 0.6 * len(uni)
    again = list(dict.fromkeys(again))[:200]
    for i in range(0, len(again) if good else 0, batch):
        get(again[i:i + batch], "5y", whole=True)
        time.sleep(pause)
    if good:  # a night in which Yahoo gave next to nothing does not count as done
        c.execute("INSERT OR REPLACE INTO meta VALUES ('last_run', ?)", (dt.datetime.now().isoformat(timespec="seconds"),))
    c.execute("INSERT OR REPLACE INTO meta VALUES ('last_try', ?)", (dt.datetime.now().isoformat(timespec="seconds"),))
    c.execute("INSERT OR REPLACE INTO meta VALUES ('last_count', ?)", (f"{done} saved, {failed} failed, {len(again)} reloaded, {len(uni)} in universe",))
    c.commit()
    c.close()
    return done, failed, len(uni)


def _store_moved(c, t, rows):
    """True when the saved closes and the new ones for the same days differ by more than 2%: a split (or a correction) since the last run."""
    new = {r[1]: r[5] for r in rows[:-2]}  # the last two days can still change on their own
    old = dict(c.execute("SELECT d, c FROM bars WHERE t=? AND d>=?", (t, rows[0][1])).fetchall())
    q = sorted(new[d_] / old[d_] for d_ in new if old.get(d_))
    return len(q) >= 3 and abs(q[len(q) // 2] - 1) > 0.02


def store_jumps(c):
    """Stocks whose saved closes jump by 28% or more from one day to the next in the last three months: either a big day or a split from before
    the check above existed. Each jump is looked at once."""
    since = (dt.date.today() - dt.timedelta(days=95)).isoformat()
    out, last = [], (None, None)
    for t_, d_, v in c.execute("SELECT t, d, c FROM bars WHERE d>=? ORDER BY t, d", (since,)).fetchall():
        if last[0] == t_ and last[1] and v and not 0.72 < v / last[1] < 1.39:
            out.append((t_, d_))
        last = (t_, v)
    seen = dict(c.execute("SELECT k, v FROM meta WHERE k LIKE 'jump:%'").fetchall())
    new = [(t_, d_) for t_, d_ in out if seen.get("jump:" + t_, "") < d_]
    for t_, d_ in new:
        c.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", ("jump:" + t_, d_))
    return list(dict.fromkeys(t_ for t_, _ in new))


def store_maybe_run():
    """Once each weekday evening after the close (and once right away if the store is empty)."""
    if _STORE["busy"] or time.time() - _STORE["last_try"] < (3600 if _STORE.get("bad") else 1800) or yahoo_resting():
        return
    from zoneinfo import ZoneInfo
    now = dt.datetime.now(ZoneInfo("America/New_York"))
    try:
        c = _store_conn()
        last = (c.execute("SELECT v FROM meta WHERE k='last_run'").fetchone() or [""])[0]
        c.close()
    except Exception:
        last = ""
    empty = not last
    due = now.weekday() < 5 and (now.hour, now.minute) >= (17, 30) and last[:10] != now.date().isoformat()
    if not (empty or due) or (due and _STORE.get("bad", ("", 0))[0] == now.date().isoformat() and _STORE["bad"][1] >= 3):  # three tries an evening
        return
    _STORE["busy"], _STORE["last_try"] = True, time.time()

    def go():
        ok = False
        try:
            done, _failed_n, n_ = store_update()
            ok = done >= 0.6 * n_
        except Exception as e:
            loop_log("price store", e)
        finally:
            _STORE["busy"] = False
        day = now.date().isoformat()
        if ok:
            _STORE.pop("bad", None)
            return
        n_ = (_STORE["bad"][1] if _STORE.get("bad", ("", 0))[0] == day else 0) + 1
        _STORE["bad"] = (day, n_)
        loop_log("price store", RuntimeError(f"try {n_} of 3 this evening got too few prices"))
        if n_ == 3:
            owner_push("Price store not updated", "Three tries this evening got too few prices from Yahoo. Breadth, unusual volume and setups stay at the day before.")
    threading.Thread(target=go, daemon=True).start()


_YEARS = {"1mo": 0.2, "3mo": 0.3, "6mo": 0.6, "1y": 1.1, "2y": 2.1, "5y": 5.1}


def closes(tickers, period="1y"):
    """Daily closes for many tickers. Each ticker is cached on its own, so users with different
    watchlists share the work: only tickers nobody fetched in the last 2 minutes are downloaded, in one batch."""
    tickers = list(dict.fromkeys(tickers))
    ttl = 120
    now = time.time()
    have, old, miss, was = {}, [], [], []
    fast, day0 = _fast_on(), None
    for t_ in tickers:
        key = ("c1", t_, period)
        h = S.CACHE.get(key)
        if not h or now - h[0] >= ttl:
            h2 = _hot_get(key)  # another worker or the jobs process may have it already
            if h2 and (not h or h2[0] > h[0]):
                h = _mem_put(key, h2)
        if h and now - h[0] < ttl:
            have[t_] = h[1]
            _note_age(h[0], ttl)
        elif h and fast and now - h[0] < 6 * 86400:  # last copy now, the new one a moment later
            have[t_] = h[1]
            old.append(t_)
            day0 = day0 or bars_from()
            if h[0] < day0:
                was.append(t_)
            _note_age(h[0], ttl)
        else:
            miss.append(t_)
    if miss and fast:
        day0 = day0 or bars_from()
        for t_ in list(miss):
            st = _store_quick(t_, _YEARS.get(period, 1.1))
            if st is not None:
                have[t_] = st["close"]
                old.append(t_)
                miss.remove(t_)
                if st.index[-1].date() < dt.datetime.fromtimestamp(day0, et_now().tzinfo).date():
                    was.append(t_)
    if old:
        _note_old()
        _closes_bg(old, period)
    if miss and crowded():
        raise RuntimeError(CROWD)
    if miss:
        late = _held(_closes_get, miss, period, ttl, have)  # Yahoo did not have these: their last known prices, and when those are from
        if late:
            day0 = day0 or bars_from()
            was += [t_ for t_, at in late.items() if at < day0]
            if len(have) - len(late) < len(late):  # one stock that is no longer listed does not make a whole page old
                _note_age(min(late.values()), ttl, stale=True)
    if not have:
        return pd.DataFrame()
    df = pd.concat([have[t_].rename(t_) for t_ in tickers if t_ in have], axis=1).dropna(how="all")
    df.attrs["was"] = tuple(was)  # their last bar is from before today: no "today" move until the new prices are here
    return df


def moved(px, t):
    """Today's move of one stock in a list of closes, in %, or None while its prices are still from an earlier day."""
    return None if t in px.attrs.get("was", ()) else ret(px[t].dropna(), 1)


_CBG, _CBG_LOCK = {}, threading.Lock()


def _closes_bg(tickers, period):
    """Refresh prices behind the page. Requests that arrive together are joined into one download."""
    with _CBG_LOCK:
        _CBG.setdefault(period, set()).update(tickers)

    def go():
        while True:
            time.sleep(0.05)  # let requests that arrive together join this download
            with _CBG_LOCK:
                todo = _CBG.pop(period, None)
            if not todo:
                return
            now = time.time()
            todo = [t_ for t_ in sorted(todo) if now - (S.CACHE.get(("c1", t_, period)) or (0,))[0] >= 120]
            if todo:
                _closes_get(todo, period, 120, {})
    _bg(("closes", period), go)


_BQ = {"off": 0.0}


QUOTE_MORE = ("shortName", "longName", "quoteType", "marketCap", "regularMarketPrice", "regularMarketPreviousClose", "regularMarketOpen", "regularMarketTime",
              "preMarketPrice", "preMarketChangePercent", "preMarketTime", "postMarketPrice", "postMarketChangePercent", "postMarketTime")


def yahoo_quotes(tickers, size=180, full=False):
    """The last price and today's move of many tickers in a few requests: {ticker: (price, move in %, when)}. It is the request our library makes
    for one stock, with more names in it. Empty when Yahoo does not answer it: everything that uses this can also do without.
    full=True gives {ticker: the fields in QUOTE_MORE} instead, with the pre-market and after-hours prices."""
    tickers = list(dict.fromkeys(tickers))
    if not tickers or time.time() < _BQ["off"] or os.environ.get("RT_MANY_QUOTES", "").strip().lower() == "off":
        return {}
    out = {}
    try:
        _yf()
        from yfinance.data import YfData
        d = YfData()
        for i in range(0, len(tickers), size):
            j = d.get_raw_json("https://query1.finance.yahoo.com/v7/finance/quote",
                               params={"symbols": ",".join(tickers[i:i + size]), "formatted": "false", "lang": "en-US", "region": "US"})
            for q in ((j or {}).get("quoteResponse") or {}).get("result") or []:
                if full:
                    out[str(q.get("symbol"))] = {k_: q[k_] for k_ in QUOTE_MORE if q.get(k_) is not None}
                    continue
                px, prev, chg = num(q.get("regularMarketPrice")), num(q.get("regularMarketPreviousClose")), num(q.get("regularMarketChangePercent"))
                if px and px > 0:
                    out[str(q.get("symbol"))] = (px, chg if chg is not None else (px / prev - 1) * 100 if prev else None, num(q.get("regularMarketTime")))
    except Exception as e:
        _note_limit(e)
        loop_log("many quotes at once", e)
        _BQ["off"] = time.time() + 1800
        return {}
    if len(tickers) > 5 and len(out) < len(tickers) * 0.5:  # an answer with most of it missing: better the slow way for a while
        _BQ["off"] = time.time() + 1800
    return out


def _closes_top_up(names, period, have):
    """Stocks whose year of closes was already downloaded this trading day only need their last price: one request for all of them.
    Returns the ones that still need the real download."""
    day0, base = bars_from(), {}
    for t_ in names:
        if not re.fullmatch(r"\^?[A-Z][A-Z\-]{0,6}", t_) or t_.endswith("-USD"):
            continue  # futures, currencies and coins count their days differently
        h = S.CACHE.get(("c1", t_, period)) or _hot_get(("c1", t_, period))
        if h and h[0] >= day0 and len(h[1]) > 1:
            base[t_] = h[1]
    Q = yahoo_quotes(list(base)) if len(base) > 1 else {}
    if not Q:
        return names
    from zoneinfo import ZoneInfo
    tz, got = ZoneInfo("America/New_York"), time.time()
    for t_, s_ in base.items():
        q = Q.get(t_)
        if not q or not q[2]:
            continue
        day = pd.Timestamp(dt.datetime.fromtimestamp(q[2], tz).date())
        last = s_.index[-1]
        if day < last or abs(q[0] / float(s_.iloc[-1]) - 1) > 0.35:  # not the same day, or a jump that needs a second look (a split)
            continue
        s_ = s_.copy()
        s_.loc[day] = q[0]
        _mem_put(("c1", t_, period), (got, s_))
        _hot_put(("c1", t_, period), got, s_)
        have[t_] = s_
        _note_age(got, 120)
    return [t_ for t_ in names if t_ not in have]


def _closes_get(miss, period, ttl, have):
    """Download these tickers into the cache and into have. If someone is already downloading one of them, wait for that instead.
    Returns the ones that only have a last known price, and when that is from."""
    yf = _yf()
    mine, wait, now = [], [], time.time()
    with S.CFLY_LOCK:
        for t_ in miss:
            if now - (S.CACHE.get(("c0", t_, period)) or (0,))[0] < ttl:
                continue  # Yahoo had nothing for it a moment ago (delisted or mistyped): do not ask again on every page
            ev = S.CFLY.get((t_, period))
            if ev is None:
                S.CFLY[(t_, period)] = threading.Event()
                mine.append(t_)
            else:
                wait.append((t_, ev))
    err = None
    theirs = [t_ for t_ in mine if not _claim(("c1", t_, period))]  # another worker is downloading these right now
    own = [t_ for t_ in mine if t_ not in theirs]

    def download(names):
        px = yf.download(names, period=period, interval="1d", auto_adjust=True, progress=False, threads=True)["Close"]
        if isinstance(px, pd.Series):
            px = px.to_frame(names[0])
        px.index = pd.to_datetime(px.index).tz_localize(None)
        px = px.dropna(how="all")
        got = time.time()
        for t_ in names:
            if t_ in px and px[t_].notna().any():
                s_ = px[t_].dropna()
                _mem_put(("c1", t_, period), (got, s_))
                _hot_put(("c1", t_, period), got, s_)
                have[t_] = s_
                _note_age(got, ttl)
            else:
                _mem_put(("c0", t_, period), (got, 0))
    try:
        rest = _closes_top_up(own, period, have) if len(own) > 1 else own
        if rest:
            download(rest)
        if theirs:
            until, late = time.time() + 10, []
            for t_ in theirs:
                h = _elsewhere(("c1", t_, period), now - ttl, until)
                if h:
                    have[t_] = _mem_put(("c1", t_, period), h)[1]
                    _note_age(h[0], ttl)
                else:
                    late.append(t_)
            if late:
                download(late)
    except Exception as e:
        err = e
        for t_ in mine:
            _mem_put(("c0", t_, period), (time.time() - ttl + FAIL_REST, 0))
    finally:
        for t_ in own:
            _unclaim(("c1", t_, period))
        with S.CFLY_LOCK:
            done = [S.CFLY.pop((t_, period), None) for t_ in mine]
        for ev in done:
            if ev is not None:
                ev.set()
    for t_, ev in wait:
        ev.wait(20)
        h = S.CACHE.get(("c1", t_, period))
        if h and time.time() - h[0] < ttl:
            have[t_] = h[1]
            _note_age(h[0], ttl)
    if err is None and not have and (src_failed_since(now - ttl, "Yahoo Finance") or source_down()):  # Yahoo's library keeps a refusal to itself and gives an empty table
        err = RuntimeError("Yahoo Finance is not answering right now. Try again in a few minutes.")
    now, late = time.time(), {}
    for t_ in miss:  # source failed (with an error, or quietly with an empty answer): the last good series, then our own price store
        if t_ in have:
            continue
        h = S.CACHE.get(("c1", t_, period))
        if h and now - h[0] < 6 * 3600:
            have[t_], late[t_] = h[1], h[0]
            continue
        st = store_daily(t_, _YEARS.get(period, 5))
        if st is not None and not st.empty:
            have[t_], late[t_] = st["close"], close_ts(st.index[-1])
    if err is not None and not have:
        raise err
    return late


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn)  # only gains gives 100, no change at all gives nothing


def ret(s, days):
    s = s.dropna()
    if len(s) <= days:
        return None
    return (s.iloc[-1] / s.iloc[-1 - days] - 1) * 100


def back(s, **off):
    """The move in % since the last price on or before that long ago, by date: back(s, years=1). Coins have a price every day, stocks do not,
    so a number of rows is not a length of time. None when the prices do not go back that far."""
    s = s.dropna()
    if len(s) < 2:
        return None
    goal = s.index[-1] - pd.DateOffset(**off)
    old = s[s.index <= goal]
    base = old.iloc[-1] if len(old) else s.iloc[0] if (s.index[0] - goal).days <= 7 else None  # a one-year download can begin a few days late
    return None if base is None else float(s.iloc[-1] / base - 1) * 100


def stock_days(px):
    """Without the days on which only coins have a price, when stocks are in the table too."""
    st = [c for c in px.columns if not re.search(r"-[A-Z]{3,4}$|=", c)]
    return px[px[st].notna().any(axis=1)] if st and len(st) < len(px.columns) else px


def ytd(s):
    s = s.dropna()
    if s.empty:
        return None
    prev = s[s.index.year < s.index[-1].year]
    base = prev.iloc[-1] if len(prev) else s.iloc[0]
    return (s.iloc[-1] / base - 1) * 100


# ------------------------------------------------------------------ GP: price chart
DAILY_DAYS = {"1M": 22, "3M": 64, "6M": 127, "YTD": None, "1Y": 253, "2Y": 505, "5Y": 1260}
INTRA = {"1D": ("1d", "5m"), "5D": ("5d", "30m")}
LONG = {"10Y": ("10y", "1wk"), "MAX": ("max", "1mo")}
GP_ADD = ["AVERAGES", "BANDS", "VWAP", "MACD", "EARNINGS"]
# Indicators people can stack on a chart (TradingView-style picker). Code:length, e.g. SMA:50, EMA:9, RSI:14, BB:20.
GP_IND = [  # code, name, group, default length (None = no length), where it draws
    ("SMA", "Simple moving average", "Moving averages", 50, "price"),
    ("EMA", "Exponential moving average", "Moving averages", 20, "price"),
    ("BB", "Bollinger bands", "Volatility and volume", 20, "price"),
    ("VWAP", "VWAP", "Volatility and volume", None, "price"),
    ("VOL", "Volume", "Volatility and volume", None, "volume"),
    ("ATR", "ATR (average true range)", "Volatility and volume", 14, "pane"),
    ("OBV", "On-balance volume", "Volatility and volume", None, "pane"),
    ("RSI", "RSI", "Momentum", 14, "pane"),
    ("MACD", "MACD (12, 26, 9)", "Momentum", None, "pane"),
    ("STOCH", "Stochastic (14, 3)", "Momentum", 14, "pane"),
    ("MOVE", "Move lines (where it turns, how far it can go)", "Levels", None, "price"),
    ("EARN", "Earnings dates", "Events", None, "markers"),
]
GP_IND_MAP = {c[0]: c for c in GP_IND}
GP_IND_DEFAULT = "SMA:50,SMA:200,VOL,RSI:14"
GP_ADD_OLD = {"AVERAGES": "SMA:50,SMA:200,VOL,RSI:14", "BANDS": "BB:20,VOL,RSI:14", "VWAP": "VWAP,VOL,RSI:14", "MACD": "SMA:50,SMA:200,VOL,MACD", "EARNINGS": "SMA:50,SMA:200,VOL,RSI:14,EARN"}
OVERLAY_COLORS = ["#ffffff", "#c586ff", "#7fb3ff", "#ffb347", "#4fd1c5", "#ff7eb6", "#a3e635"]


def gp_ind_parse(ind):
    """'SMA:50,ema:9,RSI' -> [('SMA',50),('EMA',9),('RSI',14)]; unknown codes dropped, lengths kept sane, at most 10."""
    out = []
    for part in re.split(r"[,\s]+", str(ind or "").upper()):
        if not part:
            continue
        code, _, n = part.partition(":")
        if code not in GP_IND_MAP:
            continue
        d = GP_IND_MAP[code][3]
        if d is None:
            item = (code, None)
        else:
            try:
                v = int(float(n)) if n else d
            except ValueError:
                v = d
            item = (code, max(2, min(400, v)))
        if item not in out:
            out.append(item)
    return out[:10]


def gp_ind_text(items):
    return ",".join(c if n is None else f"{c}:{n}" for c, n in items)


GP_WARM = 260  # bars from before the picture, so a 200-bar average and the RSI are right from the first bar on
GP_IV = {"1D": ("1m", "5m", "15m", "1h"), "5D": ("5m", "15m", "30m", "1h")}   # one candle; the first pick is what INTRA says
GP_IV_NAME = {"1m": "1 min", "5m": "5 min", "15m": "15 min", "30m": "30 min", "1h": "1 hour"}
GP_FETCH = {("1D", "1m"): "5d", ("1D", "5m"): "5d", ("1D", "15m"): "1mo", ("1D", "1h"): "3mo", ("5D", "5m"): "1mo", ("5D", "15m"): "1mo", ("5D", "30m"): "1mo", ("5D", "1h"): "3mo"}


def gp_pick(t, period, bars="", iv="", ext=""):
    """(one candle, with the hours before and after trading?) from what was clicked or remembered. bars: "1D:1m,5D:15m,ext"."""
    if period not in INTRA:
        return "", False
    kept = dict(x.partition(":")[::2] for x in str(bars or "").split(","))
    iv = next((x for x in (str(iv or ""), kept.get(period, ""), INTRA[period][1]) if x in GP_IV[period]))
    return iv, gp_stock(t) and (str(ext) == "1" if str(ext) in ("0", "1") else "ext" in kept)


def gp_stock(t):
    return not (t.startswith("^") or t.endswith(("=F", "=X", "-USD")))


def gp_regular(ix):
    """Which bars are from 9:30 to 4:00 New York (1:00 on short days)."""
    ix = ix.tz_convert("America/New_York") if ix.tz is not None else ix
    return np.array([_trading_day(d.date()) and dt.time(9, 30) <= d.time() < (dt.time(13) if d.date().isoformat() in PAPER_EARLY else dt.time(16)) for d in ix], bool)


def gp_days(df, t):
    """The trading day of each bar. For futures it starts at 6 pm New York the evening before."""
    if not t.endswith("=F"):
        return [d.date() for d in df.index]
    ix = df.index.tz_convert("America/New_York") if df.index.tz is not None else df.index
    return [fut_day(d) for d in ix]


def gp_bars(t, period, iv, ext=False):
    """Bars for 1D and 5D: (all of them with the stretch before the picture, the ones to draw). The picture is the last trading day, or the last five."""
    def first(df):
        days = gp_days(df, t)
        return days.index(sorted(set(days))[-(1 if period == "1D" else 5):][0])

    def load():
        df = yft(t).history(period=GP_FETCH[(period, iv)], interval=iv, prepost=ext, auto_adjust=False).rename(columns=str.lower)
        df = df[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])
        return df.iloc[max(0, first(df) - GP_WARM):] if len(df) else df
    df = cached(("gpbars", t, period, iv, ext), 60, load)
    if df.empty:
        raise ValueError(f"No price data for {t}")
    return df, df.iloc[first(df):]


def gp_vwap(t, period, iv, df, ext):
    """The average price paid since the day began, at the end of each bar. Always added up from bars of 5 minutes or less, so it is the same line on every
    interval, and from regular hours only for stocks (Yahoo gives no volume for the others)."""
    src = df if iv in ("1m", "5m") else gp_bars(t, period, "5m")[0]
    if ext and src is df:
        src = src[gp_regular(src.index)]
    day = pd.Series(gp_days(src, t), index=src.index)
    v = (((src["high"] + src["low"] + src["close"]) / 3 * src["volume"]).groupby(day).cumsum() / src["volume"].groupby(day).cumsum().replace(0, np.nan)).to_numpy()
    ends = df.index + pd.Timedelta(minutes={"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}[iv])
    at = src.index.searchsorted(ends) - 1
    ok = (at >= 0) & (src.index[np.maximum(at, 0)] >= df.index) if len(src) else np.zeros(len(df), bool)
    return pd.Series(np.where(ok, v[np.maximum(at, 0)] if len(src) else np.nan, np.nan), index=df.index)


def gp_base(t, period, df, full=None):
    """What the change over 1D, 5D and this year is measured from: the last close before the first bar. The other periods start at their first close."""
    if period in ("1D", "5D", "YTD"):
        try:
            c = (_naive_index(full if full is not None else daily(t, 5)[0])["close"]).dropna()
            c = c[c.index < pd.Timestamp(gp_days(df.iloc[:1], t)[0] if period in INTRA else _naive_index(df.iloc[:1]).index[0])]
            if len(c):
                return float(c.iloc[-1])
        except Exception:
            pass
    return float(df["close"].iloc[0])


GP_PERIODS = ["1D", "5D", "1M", "3M", "6M", "YTD", "1Y", "2Y", "5Y", "10Y", "MAX"]


@fn("gp", "Price chart with volume, 50/200-day averages and RSI", "AAPL GP [1D 5D 1M 3M 6M YTD 1Y 2Y 5Y 10Y MAX]")
def gp(t="", a="", period="", view="CANDLE", add="", vs="", ind="", bars="", iv="", ext="", **kw):
    t = T(t)
    ar = [x.upper() for x in args(a)]
    if "VS" in ar:
        i = ar.index("VS")
        if i + 1 < len(ar):
            vs = vs or ar[i + 1]
        ar = ar[:i] + ar[i + 2:]
    typed = [x for x in ar if x.split(":")[0] in GP_IND_MAP]  # "AAPL GP 6M RSI MACD EMA:9" works from the search box too
    if typed and not all(x in GP_ADD for x in typed):
        ind = ind or ",".join(typed)
        ar = [x for x in ar if x not in typed]
    for x in list(ar):
        if x in GP_ADD:
            add = add or x
            ar.remove(x)
    items = gp_ind_parse(ind) if str(ind or "").strip() else gp_ind_parse(GP_ADD_OLD.get(str(add or "").upper(), GP_IND_DEFAULT))
    vs = T(vs) if vs else ""
    period = (period or (ar[0] if ar else "1Y")).upper()
    if period not in GP_PERIODS:
        period = "1Y"
    view = (view or "CANDLE").upper()
    src = "yfinance"
    sma50 = sma200 = r = full = None
    if period in INTRA:
        iv, ext = gp_pick(t, period, bars, iv, ext)
        bdf, df = gp_bars(t, period, iv, ext)
    elif period in DAILY_DAYS:
        full, src = daily(t, 5)
        sma50, sma200, r = full["close"].rolling(50).mean(), full["close"].rolling(200).mean(), rsi(full["close"])
        if period == "YTD":
            df = full[full.index.year == full.index[-1].year]
        else:
            df = full.tail(DAILY_DAYS[period])
    else:
        p, i = LONG[period]
        df = cached(("hist", t, p, i), 60, lambda: yft(t).history(period=p, interval=i, auto_adjust=False).rename(columns=str.lower))
        df = df.dropna(subset=["close"])
        if df.empty:
            raise ValueError(f"No price data for {t}")
    intra = period in INTRA
    x = [d.strftime("%Y-%m-%d %H:%M") if intra else d.strftime("%Y-%m-%d") for d in df.index]
    c = df["close"]
    last, base, live = float(c.iloc[-1]), gp_base(t, period, df, full), False
    chg = (last / base - 1) * 100 if base else None
    if period == "1D" and (t.endswith(("=F", "-USD", "=X")) or market_open()):  # while it trades: the very number next to the price above
        try:
            q = quote(t)
            chg, live = (q["chg"], True) if q.get("chg") is not None else (chg, False)
        except Exception:
            pass
    upbar = (df["close"] >= df["open"]).tolist()
    traces = []
    if view == "CANDLE":
        traces.append({"type": "candlestick", "x": x, "open": df["open"].tolist(), "high": df["high"].tolist(), "low": df["low"].tolist(),
                       "close": c.tolist(), "increasing": {"line": {"color": UP}}, "decreasing": {"line": {"color": DN}}, "name": t})
    else:
        traces.append({"type": "scatter", "x": x, "y": c.tolist(), "line": {"color": AMBER, "width": 2}, "name": t})
    notes_gp, shapes_gp, panes, extra = [], [], [], {}
    has_full = period in DAILY_DAYS
    if not intra:
        bdf = full if has_full else df  # indicators use the longer daily history so a 3-month chart still gets a real 200-day average
    bc = bdf["close"]
    on = lambda s_: s_.reindex(df.index)
    ci = 0
    for code, n in items:
        nm_full = GP_IND_MAP[code][1]
        if code in ("SMA", "EMA"):
            if len(bc) < n:
                notes_gp.append(f"Not enough history for a {n}-bar {code}.")
                continue
            s_ = bc.rolling(n).mean() if code == "SMA" else bc.ewm(span=n, adjust=False).mean()
            unit = "d" if not intra and period not in LONG else ""
            traces.append({"type": "scatter", "x": x, "y": on(s_).round(4).tolist(), "line": {"color": OVERLAY_COLORS[ci % len(OVERLAY_COLORS)], "width": 1},
                           "name": f"{n}{unit} {'avg' if code == 'SMA' else 'EMA'}"})
            ci += 1
        elif code == "BB":
            mid, sd = bc.rolling(n).mean(), bc.rolling(n).std()
            for s_, nm, dash in ((mid + 2 * sd, "Upper band", "dot"), (mid, f"{n} avg (bands)", "solid"), (mid - 2 * sd, "Lower band", "dot")):
                traces.append({"type": "scatter", "x": x, "y": on(s_).round(2).tolist(), "line": {"color": "#7fb3ff", "width": 1, "dash": dash}, "name": nm})
            notes_gp.append(f"Bollinger bands: the {n}-bar average plus and minus two standard deviations. Near the upper band is stretched up, near the lower band stretched down.")
        elif code == "VWAP":
            tp = (df["high"] + df["low"] + df["close"]) / 3
            if intra:
                pv, vv = gp_vwap(t, period, iv, df, ext), pd.Series(1.0, index=df.index)
                nm = "VWAP (from 6 pm New York)" if t.endswith("=F") else "VWAP (resets daily)"
            else:
                pv, vv = (tp * df["volume"]).cumsum(), df["volume"].cumsum()
                nm = f"VWAP since {x[0]}"
            traces.append({"type": "scatter", "x": x, "y": (pv / vv.replace(0, float("nan"))).round(2).tolist(), "line": {"color": "#4fd1c5", "width": 1.5}, "name": nm})
        elif code == "RSI":
            rr = rsi(bc, n)
            panes.append([{"type": "scatter", "x": x, "y": on(rr).round(1).tolist(), "line": {"color": AMBER, "width": 1}, "name": f"RSI {n}", "levels": [30, 70]}])
        elif code == "MACD" and len(bc) >= 35:
            m = bc.ewm(span=12, adjust=False).mean() - bc.ewm(span=26, adjust=False).mean()
            sg = m.ewm(span=9, adjust=False).mean()
            h = on(m - sg)
            panes.append([{"type": "bar", "x": x, "y": h.round(3).tolist(), "name": "MACD histogram",
                           "marker": {"color": ["rgba(61,220,132,.6)" if (v or 0) >= 0 else "rgba(255,95,86,.6)" for v in h.fillna(0)]}},
                          {"type": "scatter", "x": x, "y": on(m).round(3).tolist(), "line": {"color": AMBER, "width": 1}, "name": "MACD"},
                          {"type": "scatter", "x": x, "y": on(sg).round(3).tolist(), "line": {"color": "#7fb3ff", "width": 1}, "name": "Signal"}])
        elif code == "STOCH":
            lo, hi = bdf["low"].rolling(n).min(), bdf["high"].rolling(n).max()
            kk = (100 * (bc - lo) / (hi - lo).replace(0, float("nan"))).rolling(3).mean()
            dd = kk.rolling(3).mean()
            panes.append([{"type": "scatter", "x": x, "y": on(kk).round(1).tolist(), "line": {"color": AMBER, "width": 1}, "name": f"Stoch %K {n}", "levels": [20, 80]},
                          {"type": "scatter", "x": x, "y": on(dd).round(1).tolist(), "line": {"color": "#7fb3ff", "width": 1}, "name": "%D"}])
        elif code == "ATR":
            pc = bc.shift(1)
            tr_ = pd.concat([bdf["high"] - bdf["low"], (bdf["high"] - pc).abs(), (bdf["low"] - pc).abs()], axis=1).max(axis=1)
            panes.append([{"type": "scatter", "x": x, "y": on(tr_.ewm(alpha=1 / n, adjust=False).mean()).round(3).tolist(), "line": {"color": "#ff7eb6", "width": 1}, "name": f"ATR {n}"}])
        elif code == "OBV":
            ob = (np.sign(bc.diff().fillna(0)) * bdf["volume"].fillna(0)).cumsum()
            panes.append([{"type": "scatter", "x": x, "y": on(ob).round(0).tolist(), "line": {"color": "#a3e635", "width": 1}, "name": "OBV"}])
        elif code == "MOVE":
            import rt_reach
            sec = [int(d.timestamp()) for d in df.index] if intra else None
            try:
                mv, say = rt_reach.on_chart(t, period, x, c.tolist(), sec, pd.Timedelta(iv.replace("m", "min")).total_seconds() if intra else 0)
            except Exception as e:  # a line that cannot be drawn never costs the chart
                loop_log("move lines", e)
                mv, say = None, "The move lines could not be worked out just now. The chart itself is fine."
            notes_gp.insert(0, say)
            if mv:
                extra["moves"] = mv
        elif code == "EARN" and not intra:
            try:
                ed = cached(("erndates_gp", t), 6 * 3600, lambda: [[pd.Timestamp(ts).strftime("%Y-%m-%d"), 0, None, None, None] for ts in yft(t).get_earnings_dates(limit=20).index])
            except Exception:
                ed = []
            shown = [e[0] for e in ed if x[0] <= e[0] <= x[-1]]
            for d in shown:
                shapes_gp.append({"type": "line", "xref": "x", "x0": d, "x1": d, "yref": "paper", "y0": 0.24, "y1": 1, "line": {"color": "#7fb3ff", "width": 1, "dash": "dot"}})
            notes_gp.append(f"The E markers show {len(shown)} earnings reports in this window." if shown else "No earnings reports in this window. ETFs, indexes and futures do not report earnings.")
    if vs and vs != t:
        try:
            if period in INTRA:
                vdf = gp_bars(vs, period, iv, ext and gp_stock(vs))[1]
                o, vb = vdf["close"].reindex(df.index).ffill(), gp_base(vs, period, vdf)
            elif period in DAILY_DAYS:
                vf = daily(vs, 5)[0]
                o = _naive_index(vf)["close"].reindex(_naive_index(df).index).ffill()
                vb = gp_base(vs, period, df, vf) if period == "YTD" else None
            else:
                p2, i2 = LONG[period]
                o = cached(("hist", vs, p2, i2), 60, lambda: yft(vs).history(period=p2, interval=i2, auto_adjust=False).rename(columns=str.lower))["close"]
                o, vb = o.reindex(df.index).ffill(), None
            o0 = o.dropna()
            if not o0.empty:
                vb = vb or float(o0.iloc[0])
                rb = (o / vb * base).round(2)
                traces.append({"type": "scatter", "x": x, "y": rb.tolist(), "line": {"color": "#c586ff", "width": 1.5, "dash": "dash"}, "name": f"{vs} (scaled to {t})"})
                notes_gp.append(f"{vs} is scaled to start at the same price as {t}, so the gap between the lines is the out- or under-performance. {vs} {period}: {(float(o0.iloc[-1]) / vb - 1) * 100:+.1f}% vs {t} {(last / base - 1) * 100:+.1f}%.")
        except Exception:
            notes_gp.append(f"Could not load {vs} to compare.")
    if any(c_ == "VOL" for c_, _ in items):
        traces.append({"type": "bar", "x": x, "y": df["volume"].tolist(), "yaxis": "y2", "name": "Volume",
                       "marker": {"color": ["rgba(61,220,132,.45)" if u else "rgba(255,95,86,.45)" for u in upbar]}})
    # lower panes: each oscillator gets its own strip under the price (y3, y4, ...)
    np_ = len(panes)
    strip = 0.17 if np_ <= 2 else 0.5 / np_
    top_lo = np_ * (strip + 0.03)
    lay = {"xaxis": {"type": "category" if intra else "date", "rangeslider": {"visible": False}, "nticks": 8},
           "yaxis": {"domain": [top_lo + 0.22 if np_ else 0.24, 1], "type": "log" if view == "LOG" else "linear"},
           "yaxis2": {"domain": [top_lo, top_lo + 0.14] if np_ else [0, 0.18]}, "showlegend": True,
           "legend": {"orientation": "h", "y": 1.06, "x": 0}, "shapes": []}
    for k_, grp in enumerate(panes):
        ax = f"y{3 + k_}"
        lo_ = (np_ - 1 - k_) * (strip + 0.03)
        lay["yaxis" + str(3 + k_)] = {"domain": [lo_, lo_ + strip], "zeroline": True}
        for tr_ in grp:
            lv = tr_.get("levels")
            tr_["yaxis"], tr_["pane"] = ax, k_ + 1
            traces.append(tr_)
            if lv:
                lay["yaxis" + str(3 + k_)].update({"range": [0, 100], "tickvals": lv})
                lay["shapes"] += [{"type": "line", "xref": "paper", "x0": 0, "x1": 1, "yref": ax, "y0": v, "y1": v, "line": {"color": "#444", "width": 1, "dash": "dot"}} for v in lv]
    if not intra:
        lay["xaxis"]["rangebreaks"] = [{"bounds": ["sat", "mon"]}] if not t.endswith("-USD") else []
    if shapes_gp:
        lay["shapes"] += shapes_gp
    k = [kpi(f"{t} last", last), kpi(f"{period} change", chg, "spct2"),
         kpi(f"{period} high", float(df["high"].max())), kpi(f"{period} low", float(df["low"].min()))]
    if sma50 is not None:
        s50, s200, rv = num(sma50.iloc[-1]), num(sma200.iloc[-1]), num(r.iloc[-1])
        if s50:
            k.append(kpi("vs 50d avg", (last / s50 - 1) * 100, "spct1"))
        if s200:
            k.append(kpi("vs 200d avg", (last / s200 - 1) * 100, "spct1"))
        if rv is not None:
            k.append(kpi("RSI 14", rv, "num1"))
    tabs, hint = [], ""
    if intra:
        tabs = [{"param": "iv", "options": list(GP_IV[period]), "current": iv, "labels": GP_IV_NAME}]
        if gp_stock(t):
            tabs.append({"param": "ext", "options": ["0", "1"], "current": "1" if ext else "0", "toggle": "All hours"})
        if t.endswith("=F") or ext:  # from when to when stocks trade, for a lighter background there
            reg, part = gp_regular(df.index), {}
            for x_, d_, r_ in zip(x, gp_days(df, t), reg):
                if r_:
                    part.setdefault(d_, [x_, x_])[1] = x_
            extra["rth"], hint = list(part.values()), " · lighter: 9:30 to 4:00 New York" if part else ""
    return {"title": f"{t} GP", "sub": "", "ctx": t, "kpis": k, "kpis_after": True, "chg": chg, "chg_live": live,
            "tabs": [{"param": "period", "options": GP_PERIODS, "current": period},
                     {"param": "view", "options": ["CANDLE", "LINE", "LOG"], "current": view}] + tabs,
            "ind": {"current": gp_ind_text(items), "items": [{"code": c_, "n": n_, "name": GP_IND_MAP[c_][1]} for c_, n_ in items],
                    "catalog": [{"code": c_[0], "name": c_[1], "group": c_[2], "n": c_[3]} for c_ in GP_IND]},
            "params": {"vs": vs} if vs else {},
            "notes": notes_gp,
            "blocks": [{**chart(traces, lay, 520), "kind": "price", **extra}], "source": f"{'Yahoo Finance' if 'yfinance' in src else src} · {len(df)} bars · last one {x[-1]} · without dividends{hint}"}


# ------------------------------------------------------------------ COMP: relative performance
@fn("comp", "Compare tickers, rebased to 100", "AAPL MSFT NVDA COMP [3M 6M 1Y 2Y 5Y]")
def comp(t="", a="", period="", tickers="", **kw):
    ar = args(a)
    per_opts = ["3M", "6M", "YTD", "1Y", "2Y", "5Y"]
    period = (period or next((x for x in ar if x in per_opts), "1Y")).upper()
    names = [x for x in (str(tickers).upper().replace(",", " ").split() + [x for x in ar if x not in per_opts]) if x]
    if t and t.upper() not in names:
        names.insert(0, t.upper())
    names = list(dict.fromkeys(names))[:8]
    if len(names) < 2:
        names += [x for x in ("SPY", "QQQ") if x not in names]
    px = stock_days(closes(names, "5y")).ffill()
    end = px.index[-1]
    goal = pd.Timestamp(end.year - 1, 12, 31) if period == "YTD" else end - {"3M": pd.DateOffset(months=3), "6M": pd.DateOffset(months=6), "2Y": pd.DateOffset(years=2), "5Y": pd.DateOffset(years=5)}.get(period, pd.DateOffset(years=1))
    old = px.index[px.index <= goal]
    win = px[px.index >= old[-1]] if len(old) else px  # it starts with the last price before the window, so the first day counts too
    yr = 252 if any(not n_.endswith("-USD") for n_ in names) else 365
    traces, rows = [], []
    for i, nm in enumerate(names):
        if nm not in win:
            continue
        s = win[nm].dropna()
        if s.empty:
            continue
        traces.append({"type": "scatter", "x": [d.strftime("%Y-%m-%d") for d in s.index], "y": (s / s.iloc[0] * 100).round(2).tolist(),
                       "name": nm, "line": {"color": PALETTE[i % len(PALETTE)], "width": 2}})
        full = px[nm].dropna()
        dr = full.pct_change().dropna().tail(yr)
        rows.append({"t": nm, "last": float(full.iloc[-1]), "p": (s.iloc[-1] / s.iloc[0] - 1) * 100, "m1": back(full, months=1), "m3": back(full, months=3),
                     "ytd": ytd(full), "y1": back(full, years=1), "vol": float(dr.std() * math.sqrt(yr) * 100) if len(dr) > 20 else None,
                     "dd": float((full.tail(yr) / full.tail(yr).cummax() - 1).min() * 100), "_cmd": f"{nm} DES"})
    rows.sort(key=lambda r: -(r["p"] or -1e9))
    okn = [n_ for n_ in names if n_ in px.columns and not px[n_].dropna().empty]
    corr = px[okn].pct_change().tail(yr).corr().round(2) if 2 <= len(okn) <= 8 else None
    blocks = [form("{tickers} COMP", [("tickers", "Tickers to compare (separated by spaces)", " ".join(names))], "Compare"),
              chart(traces, {"showlegend": True, "legend": {"orientation": "h", "y": 1.08}, "yaxis": {"title": "start = 100"}}, 420),
              table(rows, [("t", "Ticker", "cmd"), ("last", "Last", "num2"), ("p", period, "spct1"), ("m1", "1M", "spct1")] +
                          [c_ for c_ in (("m3", "3M", "spct1"), ("ytd", "YTD", "spct1"), ("y1", "1Y", "spct1")) if c_[1] != period] + [ ("vol", "Vol 1Y %", "num1"), ("dd", "Max DD 1Y", "spct1")], "Performance")]
    if corr is not None:
        crow = [{"t": i, **{c: corr.loc[i, c] for c in corr.columns}} for i in corr.index]
        blocks.append(table(crow, [("t", "", "text")] + [(c, c, "num2") for c in corr.columns], "Correlation of daily returns, 1Y"))
    return {"title": " ".join(names[:4]) + " COMP", "sub": "relative performance", "ctx": names[0],
            "tabs": [{"param": "period", "options": per_opts, "current": period}], "params": {"tickers": " ".join(names)},
            "blocks": blocks, "source": "yfinance, dividend-adjusted closes"}


# ------------------------------------------------------------------ WL / MKT: watchlist and market overview
WL_DEFAULT = ["^GSPC", "NQ=F", "ES=F", "^VIX", "^TNX", "DX-Y.NYB", "CL=F", "GC=F", "BTC-USD"]
NICE = {"^GSPC": "S&P 500", "^NDX": "Nasdaq 100", "^DJI": "Dow", "^RUT": "Russell 2000", "^VIX": "VIX", "ES=F": "S&P fut", "NQ=F": "Nasdaq fut",
        "YM=F": "Dow fut", "RTY=F": "Russell fut", "^IRX": "13W bill", "^FVX": "5Y yield", "^TNX": "10Y yield", "^TYX": "30Y yield",
        "DX-Y.NYB": "Dollar index", "EURUSD=X": "EUR/USD", "USDJPY=X": "USD/JPY", "GBPUSD=X": "GBP/USD", "CL=F": "WTI crude", "GC=F": "Gold",
        "SI=F": "Silver", "HG=F": "Copper", "NG=F": "Nat gas", "BTC-USD": "Bitcoin", "ETH-USD": "Ether", "^FTSE": "FTSE 100", "^GDAXI": "DAX",
        "^N225": "Nikkei 225", "^HSI": "Hang Seng", "^STOXX50E": "Euro Stoxx 50", "XLK": "Technology", "XLF": "Financials", "XLE": "Energy",
        "XLV": "Health care", "XLY": "Cons. discretionary", "XLP": "Cons. staples", "XLI": "Industrials", "XLU": "Utilities", "XLB": "Materials",
        "XLRE": "Real estate", "XLC": "Communication"}
MKT_GROUPS = {"US indices": ["^GSPC", "^NDX", "^DJI", "^RUT", "^VIX"], "Futures": ["ES=F", "NQ=F", "YM=F", "RTY=F"],
              "Rates": ["^IRX", "^FVX", "^TNX", "^TYX"], "FX": ["DX-Y.NYB", "EURUSD=X", "USDJPY=X", "GBPUSD=X"],
              "Commodities": ["CL=F", "GC=F", "SI=F", "HG=F", "NG=F"], "Crypto": ["BTC-USD", "ETH-USD"],
              "Global": ["^FTSE", "^GDAXI", "^N225", "^HSI", "^STOXX50E"],
              "Sectors": ["XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB", "XLRE", "XLC"]}


def wls_file():
    return udir() / "watchlists.json"


def wls_load():
    """All watchlists: {"active": name, "lists": {name: [tickers]}}. Migrates the old single list."""
    d = own_read(wls_file(), {})
    if d.get("lists"):
        if d.get("active") not in d["lists"]:
            d["active"] = next(iter(d["lists"]))
        return d
    w = own_read(wl_file(), []) or list(WL_DEFAULT)
    return {"active": "MAIN", "lists": {"MAIN": w}}


def wls_save(d):
    wjson(wls_file(), d)
    wjson(wl_file(), d["lists"][d["active"]])


def wl_load():
    """The active watchlist (shown in the moving strip)."""
    d = wls_load()
    return list(d["lists"][d["active"]])


def wl_all():
    """Every ticker on every watchlist, for alerts, calendar and filings."""
    d = wls_load()
    return list(dict.fromkeys(x for v in d["lists"].values() for x in v))


def spark(s, n=24):
    """The last closes for a row's small line, rounded so a list stays a small answer."""
    v = [float(x) for x in s.dropna().iloc[-n:]]
    return [round(x, 4 if abs(x) < 10 else 2) for x in v] if len(v) > 1 else []


_NAMES = {}


def short_name(t):
    """A company's name from what this server already has (the summary it keeps on disk). A name it does not have yet is fetched
    behind the page and is there next time."""
    if NICE.get(t):
        return NICE[t]
    hit = _NAMES.get(t)
    if hit:
        return hit
    d = (S.CACHE.get(("info2", t)) or (0, {}))[1] or {}
    if not d:
        try:
            d = json.loads((DATA / "cache" / ("info_" + hashlib.sha1(t.encode()).hexdigest()[:16] + ".json")).read_text(encoding="utf-8"))
        except Exception:
            d = {}
    nm = d.get("shortName") or d.get("longName") or ""
    if nm:
        if len(_NAMES) > 4000:
            _NAMES.clear()
        _NAMES[t] = nm
    elif sum(1 for k_ in _REFRESHING if isinstance(k_, tuple) and k_[:2] == ("ahead", "name")) < 3:
        ahead(("name", t), lambda: info(t))
    return nm


def perf_rows(tickers, px):
    rows = []
    for nm in tickers:
        if nm not in px:
            continue
        s = px[nm].dropna()
        if len(s) < 2:
            continue
        rows.append({"t": nm, "name": NICE.get(nm, ""), "last": float(s.iloc[-1]), "d1": moved(px, nm), "w1": back(s, weeks=1), "m1": back(s, months=1),
                     "ytd": ytd(s), "y1": back(s, years=1), "_cmd": f"{nm} GP"})
    return rows


@fn("wl", "Watchlist strip. Add or remove tickers", "WL · WL ADD TSLA · WL DEL TSLA · WL RESET", ticker=False, group="Markets")
def wl(t="", a="", **kw):
    ar = args(a)
    d = wls_load()
    msg = ""
    lst = str(kw.get("list") or "").upper().strip()
    if ar and ar[0] in ("NEW", "USE", "DROP") and len(ar) > 1:
        nm = "-".join(ar[1:])[:20]
        if ar[0] == "NEW":
            if nm in d["lists"]:
                msg = f"You already have a list called {nm}. Switched to it."
            elif len(d["lists"]) >= 10:
                raise ValueError("You can have up to 10 watchlists. Delete one first with WL DROP name.")
            else:
                d["lists"][nm] = []
                msg = f"Made a new list called {nm}. Add tickers below."
            d["active"] = nm
        elif ar[0] == "USE":
            if nm not in d["lists"]:
                raise ValueError(f"No list called {nm}. Your lists: {', '.join(d['lists'])}")
            d["active"] = nm
        elif ar[0] == "DROP":
            if nm not in d["lists"]:
                raise ValueError(f"No list called {nm}.")
            if len(d["lists"]) == 1:
                raise ValueError("That is your only list. Make another one first, or use WL RESET to empty it back to the default.")
            del d["lists"][nm]
            if d["active"] == nm:
                d["active"] = next(iter(d["lists"]))
            msg = f"Deleted the list {nm}." + (" It is not shared any more either." if unshare(nm) else "")
        wls_save(d)
    elif not ar and lst and lst in d["lists"] and lst != d["active"]:
        d["active"] = lst
        wls_save(d)
    w = d["lists"][d["active"]]
    if ar and ar[0] == "ORDER":
        # New order for the active list. Only reorders tickers already on it; anything not named keeps its place at the end.
        seen = []
        for x in ar[1:]:
            if x in w and x not in seen:
                seen.append(x)
        w[:] = seen + [x for x in w if x not in seen]
        wls_save(d)
    if ar and ar[0] in ("ADD", "DEL", "RESET"):
        if ar[0] == "RESET":
            w[:] = list(WL_DEFAULT) if d["active"] == "MAIN" or len(d["lists"]) == 1 else []
        for x in ar[1:]:
            if ar[0] == "ADD" and x not in w:
                if not ok_ticker_text(x):
                    raise ValueError(f"{x[:20]} does not look like a ticker. Use letters and numbers, for example AAPL or BRK-B.")
                if len(w) >= 40:
                    raise ValueError("A watchlist holds up to 40 tickers. Make another list with WL NEW name.")
                w.append(x)
            if ar[0] == "DEL" and x in w:
                w.remove(x)
        wls_save(d)
    try:
        px = closes(w, "1y") if w else None
        rows = perf_rows(w, px) if w else []
    except RuntimeError:  # no price for any of them: the list itself is still theirs to see and change
        px, rows = {}, [{"t": x, "name": NICE.get(x, ""), "last": None, "d1": None, "_cmd": f"{x} GP"} for x in w]
        _note_age(source_down() or time.time(), 60, stale=True)
    for r in rows:
        r["name"] = r["name"] or short_name(r["t"])
        r["del"] = f"remove|WL DEL {r['t']}"
    names = [*d["lists"]]
    cols = [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("last", "Last", "num2"), ("d1", "1D", "spct2"), ("w1", "1W", "spct1"),
            ("m1", "1M", "spct1"), ("ytd", "YTD", "spct1"), ("y1", "1Y", "spct1"), ("del", "", "cmdbtn")]
    notes = ([msg] if msg else []) + [f"The list you pick here is the one in the moving strip at the top. Alerts, the calendar and filings follow every list ({len(names)} now)."]
    shared = next((k_ for k_, v in _lists().items() if v.get("owner") == (uid() or "local") and v.get("list") == d["active"]), None)
    if shared:
        notes.append(f"You share this list with everybody (Shared watchlists, number {shared}). They also see what you add later. Your other lists are yours alone.")
    return {"title": "WL", "sub": f"watchlist: {d['active'].lower()}", "lists": names, "active": d["active"],
            "quotes": [{"t": r["t"], "name": r["name"], "last": r["last"], "chg": r["d1"], "sp": spark(px[r["t"]]) if r["t"] in px else []} for r in rows],
            "tabs": [{"param": "list", "options": names, "current": d["active"]}] if len(names) > 1 else [],
            "notes": notes, "next": ([f"LISTS UNSHARE {shared}"] if shared else []) + (["WL RESET"] if d["active"] == "MAIN" else []) + ([f"WL DROP {d['active']}"] if len(names) > 1 else []),
            "blocks": [grid(form("WL ADD {ticker}", [("ticker", f"Add a ticker to {d['active'].lower()}", "")], "Add"),
                            form("WL NEW {name}", [("name", "Start another list (for example SWINGS or EARNINGS)", "")], "New list")),
                       table(rows, cols) if rows else {"type": "text", "text": "This list is empty. Add a ticker above."}],
            "source": "yfinance (some quotes delayed). Moves of a week and longer include dividends."}


@fn("mkt", "Market overview: indices, futures, rates, FX, commodities, sectors", "MKT", ticker=False, group="Markets")
def mkt(t="", a="", **kw):
    return dict(cached(("mktpage",), 45, _mkt_build))  # the same for everyone: built once, shared


def _mkt_build():
    allt = [x for g in MKT_GROUPS.values() for x in g]
    px = closes(allt, "2y")
    cols = [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("last", "Last", "num2"), ("d1", "1D", "spct2"), ("w1", "1W", "spct1"),
            ("m1", "1M", "spct1"), ("ytd", "YTD", "spct1"), ("y1", "1Y", "spct1")]
    blocks = []
    sec = perf_rows(MKT_GROUPS["Sectors"], px)
    if sec:
        s1 = sorted(sec, key=lambda r: r["d1"] or 0)
        s2 = sorted(sec, key=lambda r: r["m1"] or 0)
        bar = lambda rows, key, ttl: chart([{"type": "bar", "orientation": "h", "y": [r["name"] for r in rows], "x": [r[key] for r in rows],
                                              "marker": {"color": [UP if (r[key] or 0) >= 0 else DN for r in rows]}}],
                                            {"margin": {"l": 150, "r": 20, "t": 10, "b": 30}, "xaxis": {"ticksuffix": "%"}}, 300, ttl)
        blocks.append(grid(bar(s1, "d1", "Sectors, 1 day"), bar(s2, "m1", "Sectors, 1 month")))
    pairs = list(MKT_GROUPS.items())
    for i in range(0, len(pairs), 2):
        blocks.append(grid(*[table(perf_rows(g, px), cols, name) for name, g in pairs[i:i + 2]]))
    k = []
    for nm in ("^GSPC", "NQ=F", "^VIX", "^TNX", "DX-Y.NYB", "CL=F"):
        if nm in px:
            s = px[nm].dropna()
            k.append(kpi(f"{NICE.get(nm, nm)}  {ret(s, 1):+.2f}%" if ret(s, 1) is not None else NICE.get(nm, nm), float(s.iloc[-1])))
    return {"title": "MKT", "sub": "market overview", "kpis": k, "blocks": blocks, "source": "yfinance. Yields shown as index level (10Y 4.84 = 4.84%). Some quotes delayed."}


# ------------------------------------------------------------------ search and quote (used by the page itself)
def search(q, n=7):
    def load():
        yf = _yf()
        out = []
        for x in (yf.Search(q, max_results=n, news_count=0).quotes or [])[:n]:
            if x.get("symbol"):
                out.append({"t": x["symbol"], "name": x.get("shortname") or x.get("longname") or "", "type": (x.get("quoteType") or "").title(),
                            "exch": x.get("exchDisp") or x.get("exchange") or ""})
        return out
    return cached(("search", q.lower()), 3600, load)


def resolve(q):
    """Accept a ticker or a company name and return a ticker."""
    q = (q or "").strip()
    if not q:
        raise ValueError("Type a company name or ticker first")
    t = q.upper()
    if " " not in t and len(t) <= 12:
        if _fast_on() and _store_quick(t, 0.3) is not None:  # we save its prices every night: a real ticker, no need to ask
            return t
        try:
            i = info(t)
            if num(i.get("currentPrice")) or num(i.get("regularMarketPrice")) or num(i.get("previousClose")) or known_close(t):
                return t
        except Exception:
            pass
    try:
        hits = search(q)
    except Exception:
        hits = []
    if hits:
        return hits[0]["t"]
    raise ValueError(f'Nothing found for "{q}". Try the ticker symbol.')


@fn("find", "Search companies by name", "", ticker=False, hidden=True)
def find(q="", **kw):
    q = (q or "").strip()
    return {"hits": search(q) if len(q) >= 2 else []}


@fn("quote", "Quick quote for the header", "", hidden=True)
def quote(t="", **kw):
    t = T(t)

    def load():
        px = {}

        def live():
            try:
                fi = yft(t).fast_info
                px["last"] = num(fi["last_price"])
                px["prev"] = num(fi["regular_market_previous_close"])  # not "previous_close": that one is the last trade after hours
            except Exception:
                pass
        th = threading.Thread(target=live, daemon=True)  # both at once: the summary alone takes a second or more
        th.start()
        i = info(t)
        th.join(10)
        last, prev, ylast, yprev = px.get("last"), px.get("prev"), num(i.get("regularMarketPrice")), num(i.get("regularMarketPreviousClose"))
        last = last or num(i.get("currentPrice")) or ylast
        if yprev and ylast and last and abs(ylast / last - 1) < 1e-5:  # Yahoo's own summary is from the same moment: use its close of the day before
            prev = yprev
        prev = prev or yprev or num(i.get("previousClose"))
        return {"t": t, "name": i.get("longName") or i.get("shortName") or NICE.get(t, t), "last": last,
                "chg": (last / prev - 1) * 100 if last and prev else None, "abs": last - prev if last and prev else None,
                "type": i.get("quoteType") or "", "cur": i.get("currency") or "", "exch": i.get("fullExchangeName") or i.get("exchange") or "",
                "close_ts": num(i.get("regularMarketTime")),
                "post": num(i.get("postMarketPrice")), "post_ts": num(i.get("postMarketTime")),
                "pre": num(i.get("preMarketPrice")), "pre_ts": num(i.get("preMarketTime"))}
    key = ("quote", t)
    if _fast_on():
        h = _peek(key)
        if not h or not (time.time() - h[0] < 20 or _fast_ok(h[0], 20)):
            q = quote_last(t, h)
            if q:
                _refresh_bg(key, lambda: quote_known(t, load), None, 20)
                _note_old()
                return q
    return cached(key, 20, lambda: quote_known(t, load))


def quote_known(t, load):
    """The quote as it comes. Without a price in it: the last one we know with the time it is from, and today's move only when it is from today."""
    t0 = time.time()
    q = load()
    if q.get("last"):
        i = _peek(("info2", t)) if src_failed_since(t0, "Yahoo Finance") else None
        if i and t0 - i[0] > 60 and q["last"] in (num(i[1].get("currentPrice")), num(i[1].get("regularMarketPrice"))):
            _note_age(i[0], 20, stale=True)  # the live price did not come, this one is out of the summary, which is kept for a quarter of an hour
        return q
    h = _peek(("quote", t))
    if h and h[1].get("last"):
        at = h[2] if len(h) > 2 and h[2] else h[0]
        if at >= bars_from() or time.time() - at < 600:
            _note_age(at, 20, stale=True)
            return h[1]
    p = known_close(t)
    if not p:
        return q
    _note_age(p[1], 20, stale=True)
    return {**(quote_last(t, h) or q), "last": p[0], "chg": None, "abs": None, "was": 1}


def quote_last(t, h=None):
    """The last price we know, for the second it takes to get the real one: marked as old and without today's move, so nobody reads
    an old move as today's. None when we know nothing about this one."""
    blank = {"chg": None, "abs": None, "pre": None, "pre_ts": None, "post": None, "post_ts": None, "was": 1}
    if h and time.time() - h[0] < 10 * 86400 and h[1].get("last"):
        return {**h[1], **blank}
    st = _store_quick(t, 0.3)
    if st is None:
        return None
    d = _info_disk(t, days=60) or {}
    return {"t": t, "name": d.get("longName") or d.get("shortName") or NICE.get(t) or _heat_name(t) or t, "last": float(st["close"].iloc[-1]), "type": d.get("quoteType") or "",
            "cur": d.get("currency") or "", "exch": d.get("fullExchangeName") or d.get("exchange") or "", "close_ts": None, **blank}


_HN = {"t": 0.0, "n": {}}


def _heat_name(t):
    """A big company's name from the market map's lists, without asking anybody."""
    if time.time() - _HN["t"] > 900:
        names = {k_: v.get("n") for k_, v in (heat_meta_read() or {}).items() if isinstance(v, dict) and v.get("n")}
        names.update({k_: v.get("n") for k_, v in ((_saved_value(("heat_lists",)) or {}).get("sp") or {}).items() if v.get("n")})
        _HN.update(t=time.time(), n=names)
    return _HN["n"].get(t)


# ------------------------------------------------------------------ DES: company snapshot
CUR_SMALL = {"GBp": "GBP", "GBX": "GBP", "ILA": "ILS", "ZAc": "ZAR", "ZAC": "ZAR"}  # prices given in hundredths: pence, agorot, cents
CUR_WORDS = {"USD": "dollars", "EUR": "euros", "GBP": "British pounds", "JPY": "Japanese yen", "CNY": "Chinese yuan", "TWD": "Taiwan dollars", "KRW": "Korean won", "HKD": "Hong Kong dollars",
             "CAD": "Canadian dollars", "AUD": "Australian dollars", "CHF": "Swiss francs", "DKK": "Danish kroner", "SEK": "Swedish kronor", "NOK": "Norwegian kroner", "INR": "Indian rupees",
             "BRL": "Brazilian reais", "MXN": "Mexican pesos", "ILS": "Israeli shekels", "ZAR": "South African rand", "SGD": "Singapore dollars", "IDR": "Indonesian rupiah", "ARS": "Argentine pesos"}


def cur_iso(c):
    return CUR_SMALL.get(str(c or ""), str(c or "").upper())


def cur_per(c):
    """How many of the units a price is given in make one of its currency: 100 for London pence, otherwise 1."""
    return 100 if str(c or "") in CUR_SMALL else 1


def cur_words(c):
    c = cur_iso(c)
    return CUR_WORDS.get(c, c)


def div_yield(t, i):
    """Dividend yield in %. Yahoo's trailing yield is off for many foreign companies (the dividend is in the home currency, the price is not),
    so when it cannot be trusted: what was really paid in the last year, from the dividend history, or else Yahoo's own forward yield."""
    old, new = pct(i.get("trailingAnnualDividendYield")), num(i.get("dividendYield"))  # yfinance 1.9: the first is a fraction, the second already in %
    rate, px = num(i.get("dividendRate")), num(i.get("currentPrice")) or num(i.get("regularMarketPrice"))
    if new and (rate and px and 50 < rate / px * 100 / new < 200 or old and 50 < old / new < 200):
        new *= 100  # half an answer from Yahoo: then it is a fraction as well
    odd = cur_iso(i.get("currency")) != cur_iso(i.get("financialCurrency") or i.get("currency")) or cur_per(i.get("currency")) > 1 or bool(old and new and not 0.67 < old / new < 1.5)
    if not odd and (old or 0) <= 15:
        return old or new
    d = cache_peek(("divd2", t))
    if d is None:
        _bg(("dividends", t), lambda: div_data(t))  # there for the next look
    paid = (div_summary(t, d) or {}).get("yield") if d else None
    y = paid if odd and paid else new if odd else old
    return None if y and y > 15 and not (paid and 0.7 < paid / y < 1.4) else y


def metrics(t):
    i = info(t)
    px = num(i.get("currentPrice")) or num(i.get("regularMarketPrice")) or num(i.get("previousClose"))
    if not px:
        p = known_close(t)
        if p:
            px = p[0]
            if not _fast_on():  # there the page asks again in a moment
                _note_age(p[1], 60, stale=True)
    return {"t": t, "name": i.get("shortName") or i.get("longName") or t, "price": px, "mcap": num(i.get("marketCap")), "ev": num(i.get("enterpriseValue")),
            "pe": num(i.get("trailingPE")), "fpe": num(i.get("forwardPE")), "peg": num(i.get("trailingPegRatio") or i.get("pegRatio")),
            "ps": num(i.get("priceToSalesTrailing12Months")), "pb": num(i.get("priceToBook")), "evebitda": num(i.get("enterpriseToEbitda")),
            "evrev": num(i.get("enterpriseToRevenue")), "gm": pct(i.get("grossMargins")), "om": pct(i.get("operatingMargins")),
            "nm": pct(i.get("profitMargins")), "roe": pct(i.get("returnOnEquity")), "roa": pct(i.get("returnOnAssets")),
            "revg": pct(i.get("revenueGrowth")), "epsg": pct(i.get("earningsGrowth")), "rev": num(i.get("totalRevenue")), "ebitda": num(i.get("ebitda")),
            "fcf": num(i.get("freeCashflow")), "ocf": num(i.get("operatingCashflow")), "cash": num(i.get("totalCash")), "debt": num(i.get("totalDebt")),
            "de": num(i.get("debtToEquity")), "beta": num(i.get("beta")), "dy": div_yield(t, i),
            "shares": num(i.get("marketCap")) / px * cur_per(i.get("currency")) if num(i.get("marketCap")) and px else num(i.get("sharesOutstanding")), "cur": i.get("currency"), "hi": num(i.get("fiftyTwoWeekHigh")), "lo": num(i.get("fiftyTwoWeekLow")),
            "tgt": num(i.get("targetMeanPrice")), "rec": i.get("recommendationKey"), "nan": num(i.get("numberOfAnalystOpinions")),
            "si": pct(i.get("shortPercentOfFloat")), "eps": num(i.get("trailingEps")), "feps": num(i.get("forwardEps")),
            "sector": i.get("sector"), "industry": i.get("industry"), "ikey": i.get("industryKey"), "qtype": i.get("quoteType")} | fx_fix(i)


def fx_rate(frm, to):
    """How many `to` per one `frm` (for example TWD to USD), from Yahoo, cached a day."""
    frm, to = cur_iso(frm), cur_iso(to)
    if not frm or not to or frm == to:
        return 1.0
    def load():
        try:
            return float(last_price(f"{frm}{to}=X"))
        except Exception:
            return 1.0 / float(last_price(f"{to}{frm}=X"))
    return cached(("fx", frm, to), 86400, load, disk=True)


def fx_fix(i):
    """Foreign companies (TSM, BABA, ASML...) report cash flow, cash and debt in their own currency while the price is in dollars.
    Convert those to the price's currency so per-share maths (DCF, FCF yield) is not off by the exchange rate."""
    fin, cur = cur_iso(i.get("financialCurrency")), cur_iso(i.get("currency"))
    pe, fpe = num(i.get("trailingPE")), num(i.get("forwardPE"))
    pence = {"fpe": fpe / 100} if cur_per(i.get("currency")) > 1 and pe and fpe and fpe > 20 * pe > 0 else {}  # price in pence, profit in pounds
    if not fin or not cur or fin == cur:
        return pence
    keys = (("rev", "totalRevenue"), ("ebitda", "ebitda"), ("fcf", "freeCashflow"), ("ocf", "operatingCashflow"), ("cash", "totalCash"), ("debt", "totalDebt"))
    try:
        r = fx_rate(fin, cur)
    except Exception:
        return {**{k_: None for k_ in ("ev", "evrev", "evebitda", "ps", "pb", *(x[0] for x in keys))}, **pence,
                "fx_bad": f"Reports in {cur_words(fin)}, trades in {cur_words(cur)}, and the exchange rate could not be loaded."}
    out = {k_: num(i.get(src)) * r if num(i.get(src)) is not None else None for k_, src in keys}
    # Yahoo divides a price in one currency by sales in the other, so these are worked out here
    cap, rev, eb = num(i.get("marketCap")), out["rev"], out["ebitda"]
    ev = cap + (out["debt"] or 0) - (out["cash"] or 0) if cap and (out["debt"] is not None or out["cash"] is not None) else None
    out.update(ev=ev, ps=cap / rev if cap and rev and rev > 0 else None, evrev=ev / rev if ev is not None and rev and rev > 0 else None, evebitda=ev / eb if ev is not None and eb and eb > 0 else None, pb=None, **pence)
    out["fx_note"] = f"Reports in {cur_words(fin)}. Money figures are converted to {cur_words(cur)} at {r:.4g} {cur} per {fin}."
    return out


def books_to(i):
    """Up to which quarter a company's numbers go, in words, or ""."""
    q = num((i or {}).get("mostRecentQuarter"))
    if not q or not 9e8 < q < 4e9:
        return ""
    d = dt.datetime.fromtimestamp(q, dt.timezone.utc)
    return f"Sales, margins, cash and debt go up to the quarter that ended {d:%b} {d.day}, {d.year}. "


@fn("des", "Company snapshot: valuation, margins, growth, balance sheet", "AAPL DES")
def des(t="", a="", **kw):
    t = resolve(" ".join(x for x in (t, a) if x) if a and not t else t)
    i, m = info(t), metrics(t)
    if (m.get("qtype") or "EQUITY") != "EQUITY" or not m["mcap"]:
        return {"redirect": "GP", "ctx": t}
    fcfy = m["fcf"] / m["mcap"] * 100 if m["fcf"] and m["mcap"] else None
    netdebt = (m["debt"] or 0) - (m["cash"] or 0) if (m["debt"] is not None or m["cash"] is not None) else None
    up = (m["tgt"] / m["price"] - 1) * 100 if m["tgt"] and m["price"] else None
    rng = (m["price"] - m["lo"]) / (m["hi"] - m["lo"]) * 100 if m["price"] and m["hi"] and m["lo"] and m["hi"] > m["lo"] else None
    ed = i.get("earningsTimestampStart") or i.get("earningsTimestamp")
    try:
        ed = dt.datetime.fromtimestamp(int(ed)).strftime("%Y-%m-%d") if ed and int(ed) > time.time() - 86400 else None
    except Exception:
        ed = None
    def sec(title, items):
        return table([{"k": a_, "v": b_, "_fmt": c_} for a_, b_, c_ in items], [("k", title, "text"), ("v", "", "auto")])
    val = sec("Valuation", [("Market cap", m["mcap"], "big"), ("Enterprise value", m["ev"], "big"), ("P/E trailing", m["pe"], "num1"),
                            ("P/E forward", m["fpe"], "num1"), ("PEG", m["peg"], "num2"), ("EV/EBITDA", m["evebitda"], "num1"),
                            ("EV/Revenue", m["evrev"], "num1"), ("Price/Sales", m["ps"], "num1"), ("Price/Book", m["pb"], "num1"), ("FCF yield", fcfy, "pct1")])
    prof = sec("Profitability and growth", [("Revenue (TTM)", m["rev"], "big"), ("EBITDA", m["ebitda"], "big"), ("Free cash flow", m["fcf"], "big"),
                                            ("Gross margin", m["gm"], "pct1"), ("Operating margin", m["om"], "pct1"), ("Net margin", m["nm"], "pct1"),
                                            ("ROE", m["roe"], "pct1"), ("ROA", m["roa"], "pct1"), ("Revenue growth, last quarter vs a year ago", m["revg"], "spct1"),
                                            ("Earnings growth, last quarter vs a year ago", m["epsg"], "spct1")])
    bal = sec("Balance sheet and stock", [("Cash", m["cash"], "big"), ("Total debt", m["debt"], "big"), ("Net debt", netdebt, "big"),
                                          ("Debt/Equity %", m["de"], "num1"), ("Shares out", m["shares"], "big"), ("Beta", m["beta"], "num2"),
                                          ("Dividend yield", m["dy"], "pct2"), ("Short % of float", m["si"], "pct1"),
                                          ("52w position", rng, "pct1"), ("Next earnings", ed, "text")])
    street = sec("Street view", [("Analysts", m["nan"], "num0"), ("Rating", (m["rec"] or "").replace("_", " "), "text"), ("Mean target", m["tgt"], "num2"),
                                 ("Target high", num(i.get("targetHighPrice")), "num2"), ("Target low", num(i.get("targetLowPrice")), "num2"),
                                 ("Upside to mean", up, "spct1"), ("EPS trailing", m["eps"], "num2"), ("EPS forward", m["feps"], "num2")])
    k = [kpi(f"{t} price", m["price"]), kpi("Market cap", m["mcap"], "big"), kpi("P/E", m["pe"], "num1"), kpi("P/E fwd", m["fpe"], "num1"), kpi("EV/EBITDA", m["evebitda"], "num1"),
         kpi("Rev growth", m["revg"], "spct1"), kpi("Net margin", m["nm"], "pct1"), kpi("FCF yield", fcfy, "pct1")]
    blocks = [grid(val, prof), grid(bal, street)]
    if i.get("longBusinessSummary"):
        blocks.append({"type": "text", "title": "Business", "text": i["longBusinessSummary"]})
    return {"notes": [m[k_] for k_ in ("fx_note", "fx_bad") if m.get(k_)], "title": f"{t} DES", "sub": f"{m['name']} · {m['sector'] or ''} · {m['industry'] or ''}", "ctx": t, "kpis": k, "blocks": blocks,
            "next": [f"{t} GP", f"{t} FA", f"{t} RV", f"{t} DCF", f"{t} EE", f"{t} N", f"{t} INS", f"{t} HDS", f"{t} OMON"],
            "source": books_to(i) + "Yahoo Finance via yfinance. Analyst figures are Yahoo's consensus and can be thin."}


# ------------------------------------------------------------------ N: news
def news_time(s):
    """An ISO time from Yahoo as seconds, or None."""
    try:
        d = dt.datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp()
    except Exception:
        return None


NEWS_OF = {"NQ=F": "QQQ", "MNQ=F": "QQQ", "^NDX": "QQQ", "^IXIC": "QQQ", "ES=F": "SPY", "MES=F": "SPY", "^GSPC": "SPY", "^SPX": "SPY", "YM=F": "DIA", "MYM=F": "DIA", "^DJI": "DIA",
           "RTY=F": "IWM", "M2K=F": "IWM", "^RUT": "IWM"}


def news_raw(t):
    """Yahoo's headlines, newest first. It files next to nothing under index futures and indexes, so those get the stories on the fund that
    follows the same index. Stories older than three weeks only when there is hardly anything else."""
    t = NEWS_OF.get(t, t)

    def when(x):
        c = x.get("content") if isinstance(x.get("content"), dict) else x
        return news_time(c.get("pubDate") or c.get("displayTime")) or num(c.get("providerPublishTime")) or 0

    def load():
        got = sorted(yft(t).news or [], key=when, reverse=True)
        new = [x for x in got if when(x) > time.time() - 21 * 86400]
        return new if len(new) >= 4 else got
    return cached(("news", t), 300, load)


def since_moves(t, times):
    """How far the stock has moved since each moment (seconds), in percent: against the 30-minute bar the story came out in for the last
    five days, against the last close before it for older ones. None where there is no price."""
    from bisect import bisect_right
    out = [None] * len(times)
    try:
        last = num(quote(t).get("last"))
        if not last:
            return out
        idx, px = [], []
        try:
            h = now_or_next(("hist", t, "5d", "30m"), 60, lambda: yft(t).history(period="5d", interval="30m", auto_adjust=False).rename(columns=str.lower)).dropna(subset=["close"])
            idx, px = [x.timestamp() for x in h.index], list(zip(h["open"], h["close"]))
        except Exception:
            pass
        days, dpx = [], []
        try:
            s = closes([t], "1y")[t].dropna()
            days, dpx = [d_.strftime("%Y-%m-%d") for d_ in s.index], [float(v) for v in s]
        except Exception:
            pass
        from zoneinfo import ZoneInfo
        for i, ts in enumerate(times):
            if ts is None:
                continue
            base = None
            if idx and ts >= idx[0]:
                k_ = bisect_right(idx, ts) - 1
                base = float(px[k_][0] if ts - idx[k_] < 1800 else px[k_][1])   # inside a bar: its first price. After the last bar of a day: the close.
            elif days:
                d_ = dt.datetime.fromtimestamp(ts, ZoneInfo("America/New_York"))
                k_ = bisect_right(days, d_.date().isoformat() if d_.hour >= 16 else (d_.date() - dt.timedelta(days=1)).isoformat()) - 1
                base = dpx[k_] if k_ >= 0 else None
            if base:
                out[i] = round((last / base - 1) * 100, 2)
    except Exception as e:
        loop_log("since", e)
    return out


def news_top(t, n=3):
    """The newest headlines on a stock, for the Summary page."""
    raw = parse_news(news_raw(t), t, n)
    ts = [news_time(x["when"]) for x in raw]
    return [{"title": x["title"], "url": x["url"], "pub": x["pub"], "ts": a_, "since": b_} for x, a_, b_ in zip(raw, ts, since_moves(t, ts))]


@fn("n", "News headlines for a ticker", "AAPL N")
def news(t="", a="", **kw):
    t = T(t)
    ahead(("quote", t), lambda: quote(t))
    raw = news_raw(t)
    items = []
    for x in raw[:40]:
        c = x.get("content") if isinstance(x.get("content"), dict) else x
        title = c.get("title")
        url = ((c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) else None) or \
              ((c.get("clickThroughUrl") or {}).get("url") if isinstance(c.get("clickThroughUrl"), dict) else None) or c.get("link")
        pub = (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else c.get("publisher")
        when = c.get("pubDate") or c.get("displayTime")
        if not when and c.get("providerPublishTime"):
            when = dt.datetime.fromtimestamp(c["providerPublishTime"]).isoformat()
        if title and url:
            items.append({"title": title, "url": url, "meta": f"{str(when or '')[:16].replace('T', ' ')} · {pub or ''}", "text": (c.get("summary") or "")[:260],
                          "pub": pub or "", "ts": news_time(when)})
    for x, v in zip(items, since_moves(t, [x["ts"] for x in items])):
        x["since"] = v
    if not items:
        return {"title": f"{t} N", "sub": "news", "ctx": t, "blocks": [{"type": "text", "text": "No headlines returned."}], "source": "Yahoo Finance via yfinance"}
    return {"title": f"{t} N", "sub": "news", "ctx": t, "notes": [f"These are the stories about {NEWS_OF[t]}, the fund that follows the same index."] if t in NEWS_OF else [],
            "blocks": [{"type": "links", "items": items}], "source": "Yahoo Finance via yfinance"}


# ------------------------------------------------------------------ RV: peer comparison
def auto_peers(t, n=6):
    """Industry and sector leaders from Yahoo, ranked by how close they are in size to the target.
    Yahoo's list says how much of the industry each company is, so their sizes follow from that without looking up each one."""
    yf = _yf()
    m = metrics(t)
    cand, caps = {}, {}
    for cls, key in ((yf.Industry, m.get("ikey")), (yf.Sector, info(t).get("sectorKey"))):
        try:
            if key:
                d = cls(key)
                tc, total = d.top_companies, num((d.overview or {}).get("market_cap"))
                if tc is not None and len(tc):
                    for sym, row in tc.iterrows():
                        if sym != t:
                            cand.setdefault(sym, cls is yf.Industry)
                            w = num(row.get("market weight"))
                            if w and total:
                                caps.setdefault(sym, w * total)
        except Exception:
            pass
    if not cand:
        return []
    names = list(cand)[:40]
    left = [x for x in names if x not in caps]
    if left:  # no weight for these: what we already know about them, and a real lookup only when hardly anything is known
        for x in left:
            d = _info_disk(x, days=120)
            if d and num(d.get("marketCap")):
                caps[x] = num(d["marketCap"])
        left = [x for x in left if x not in caps][:max(0, 12 - len(caps))]
        if left:
            from concurrent.futures import ThreadPoolExecutor

            def cap(x):
                try:
                    return x, num(info(x).get("marketCap"))
                except Exception:
                    return x, None
            with ThreadPoolExecutor(6) as ex:
                caps.update({k_: v for k_, v in ex.map(cap, left) if v})
    mc = m.get("mcap") or 0
    scored = []
    for x in names:
        c = caps.get(x)
        if not c or not mc:
            continue
        dist = abs(math.log10(c / mc)) - (0.35 if cand[x] else 0)   # same-industry names get a head start
        scored.append((dist, x))
    scored.sort()
    return [x for _, x in scored[:n]]


@fn("rv", "Peer comparison on valuation, margins and growth", "AAPL RV [MSFT GOOGL ...]")
def rv(t="", a="", peers="", **kw):
    t = T(t)
    names = [x for x in (str(peers).upper().split() + args(a)) if x != t]
    auto = not names
    if auto:
        names = cached(("peers2", t), 86400, lambda: auto_peers(t), disk=True)
    names = [t] + list(dict.fromkeys(names))[:9]
    ahead(("closes1y", tuple(names)), lambda: closes(names, "1y"))

    def safe(x):
        try:
            return metrics(x)
        except Exception:
            return None
    got = pmap(safe, names, n=10, wait=7)
    late = [x for x, m in zip(names, got) if m is None]
    ms = [m for m in got if m and (m["price"] or m["mcap"])]
    if not ms:
        raise RuntimeError("Yahoo is slow with company numbers right now. Try again in a moment.")
    px = closes([m["t"] for m in ms], "1y").ffill()
    rows, home, fx_n = [], next((m["cur"] for m in ms if m["t"] == t), "USD"), 0
    for m in ms:
        fcfy = m["fcf"] / m["mcap"] * 100 if m["fcf"] and m["mcap"] else None
        fx_n += bool(m.get("fx_note"))
        if m["mcap"] and cur_iso(m["cur"]) != cur_iso(home):
            try:
                m["mcap"] *= fx_rate(m["cur"], home)
            except Exception:
                m["mcap"] = None
        s = px[m["t"]].dropna() if m["t"] in px else pd.Series(dtype=float)
        rows.append({**m, "y1": back(s, years=1), "fcfy": fcfy,
                     "_cmd": f"{m['t']} DES", "_cls": "total" if m["t"] == t else ""})
    keys = ["pe", "fpe", "evebitda", "ps", "gm", "om", "nm", "roe", "revg", "fcfy", "y1"]
    med = {"t": "Median", "name": "", "_cls": "abs"}
    for k_ in keys + ["mcap"]:
        v = [r[k_] for r in rows if r.get(k_) is not None]
        med[k_] = float(np.median(v)) if v else None
    cols = [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("mcap", "Mkt cap", "big"), ("pe", "P/E", "num1"), ("fpe", "Fwd P/E", "num1"),
            ("evebitda", "EV/EBITDA", "num1"), ("ps", "P/S", "num1"), ("gm", "Gross %", "num1"), ("om", "Oper %", "num1"), ("nm", "Net %", "num1"),
            ("roe", "ROE %", "num1"), ("revg", "Rev g %", "spct1"), ("fcfy", "FCF yld %", "num1"), ("y1", "1Y %", "spct1")]
    sc = [r for r in rows if r.get("fpe") and 0 < r["fpe"] < 150 and r.get("revg") is not None and -60 < r["revg"] < 300]
    blocks = [form("{t} RV {peers}", [("peers", "Compare against (tickers separated by spaces)", " ".join(n_ for n_ in names if n_ != t))], "Compare"),
              table(rows + [med], cols)]
    if len(sc) >= 3:
        blocks.append(chart([{"type": "scatter", "mode": "markers+text", "x": [r["revg"] for r in sc], "y": [r["fpe"] for r in sc],
                              "text": [r["t"] for r in sc], "textposition": "top center",
                              "marker": {"size": 12, "color": [AMBER if r["t"] == t else GREY for r in sc]}}],
                            {"xaxis": {"title": "Revenue growth YoY %"}, "yaxis": {"title": "Forward P/E"}}, 340, "Growth vs forward P/E"))
    notes = ["Peers were picked automatically: same industry or sector, closest in size. Change them in the box."] if auto else []
    if late:
        notes.append(f"Still waiting for {', '.join(late)}." if _fast_on() else f"No numbers from Yahoo for {', '.join(late)}.")
    if fx_n or any(cur_iso(m["cur"]) != cur_iso(home) for m in ms):
        notes.append(f"Foreign companies are converted to {cur_words(home)} first, so the ratios can be compared.")
    return {"title": f"{t} RV", "sub": "relative value", "ctx": t, "notes": notes, "params": {"peers": " ".join(n_ for n_ in names if n_ != t)},
            "blocks": blocks, "source": "Yahoo Finance via yfinance"}


# ------------------------------------------------------------------ DCF: reverse discounted cash flow
def fcf_ttm(t):
    """Free cash flow from the cash flow statement, used when Yahoo's summary leaves it out."""
    def load():
        tk = yft(t)
        try:
            q = tk.quarterly_cashflow
            v = q.loc["Free Cash Flow"].dropna()
            if len(v) >= 4:
                return float(v.iloc[:4].sum())
        except Exception:
            pass
        try:
            return float(tk.cashflow.loc["Free Cash Flow"].dropna().iloc[0])
        except Exception:
            return None
    return cached(("fcf", t), 3600, load)


def dcf_value(fcf, g, r, gt, years=10, fade_from=5):
    """Growth g for the first fade_from years, then fading in a straight line to gt by the final year."""
    v, cf = 0.0, fcf
    for y in range(1, years + 1):
        gy = g if y <= fade_from else g + (gt - g) * (y - fade_from) / (years - fade_from)
        cf *= 1 + gy
        v += cf / (1 + r) ** y
    return v + cf * (1 + gt) / (r - gt) / (1 + r) ** years


def implied_growth(fcf, target, r, gt):
    lo, hi = -0.5, 1.5
    if dcf_value(fcf, hi, r, gt) < target or dcf_value(fcf, lo, r, gt) > target:
        return None
    for _ in range(80):
        mid = (lo + hi) / 2
        if dcf_value(fcf, mid, r, gt) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2 * 100


def rate10y():
    """The 10-year Treasury yield, kept 15 minutes for everybody."""
    return cached(("tnx",), 900, lambda: float(yft("^TNX").history(period="5d")["Close"].dropna().iloc[-1]))


def wacc_estimate(t, m):
    """CAPM cost of equity plus after-tax cost of debt, weighted by market value. A starting point, not a fact."""
    try:
        rf = rate10y()
    except Exception:
        rf = 4.5
    raw = m.get("beta")
    # Adjusted beta (Blume: 2/3 raw + 1/3 market), the same default Bloomberg shows; raw betas overshoot for big movers
    beta = min(max(0.67 * raw + 0.33, 0.6), 2.0) if raw else 1.0
    erp = 5.0
    ke = rf + beta * erp
    kd = (rf + 1.5) * (1 - 0.21)
    e_, d_ = m.get("mcap") or 0, m.get("debt") or 0
    w = ke if e_ + d_ <= 0 else (e_ * ke + d_ * kd) / (e_ + d_)
    return round(w, 1), {"rf": rf, "beta": beta, "erp": erp, "ke": ke, "kd": kd, "we": e_ / (e_ + d_) * 100 if e_ + d_ > 0 else 100}


MONEY_FIRMS = ("bank", "insurance", "mortgage", "capital markets")  # words in Yahoo's industry names: these hold their customers' money


def sales_growth(t, m):
    """(growth of the last full year in %, the words for it). The latest quarter against a year earlier when there are no yearly sales."""
    try:
        inc = sales_by_year(t)
        a_, b_ = [inc[y] for y in sorted(y for y, v in inc.items() if v)][-2:]
        if a_ > 0:
            return (b_ / a_ - 1) * 100, "last year's revenue"
    except Exception:
        pass
    return m.get("revg"), "revenue in the last quarter, against a year before,"


def dcf_guard(t, m):
    """Cash-flow valuation does not fit banks, brokers and insurers (their cash flow is mostly customers' money)."""
    ind = (m.get("industry") or "").lower()
    if (m.get("sector") or "") == "Financial Services" and any(w in ind for w in MONEY_FIRMS):
        raise ValueError(f"{t} is a bank, broker or insurer ({m.get('industry') or 'financial'}). A cash-flow valuation does not work for them, because their cash flow "
                         f"is mostly customers' money moving in and out. Look at {t} RV (price to book and P/E against peers) or {t} SCORE instead.")
    if m.get("fx_bad"):
        raise ValueError(f"{t}: {m['fx_bad']} Try again in a minute.")


@fn("dcf", "DCF fair value: pick WACC and growth, get a value per share", "AAPL DCF · AAPL DCF wacc% growth% terminal%   e.g. META DCF 9 12 2.5 · AAPL DCF IMPLIED")
def dcf(t="", a="", r="", g="", gt="", fcf="", mode="", **kw):
    t = T(t)
    ar = args(a)
    if mode == "What the price implies" or (ar and ar[0] == "IMPLIED"):
        out = dcf_reverse(t, " ".join(ar[1:]) if ar and ar[0] == "IMPLIED" else "", r, gt, **kw)
        out["tabs"] = [{"param": "mode", "options": ["Fair value", "What the price implies"], "current": "What the price implies"}]
        return out
    nums = [num(x) for x in ar]
    pick = lambda named, i: num(named) if num(named) is not None else (nums[i] if len(nums) > i else None)
    ahead("rate10y", rate10y)
    ahead(("sales", t), lambda: sales_by_year(t))
    m = metrics(t)
    dcf_guard(t, m)
    price, shares = m["price"], m["mcap"] / m["price"] if m["mcap"] and m["price"] else m["shares"]  # every share class, and in the unit of the price (pence in London)
    base = m["fcf"] or ((fcf_ttm(t) or 0) * fx_rate(info(t).get("financialCurrency"), info(t).get("currency")) or None)
    fcf_in = pick(fcf, 3)
    f0 = fcf_in * 1e6 if fcf_in else base
    if not (f0 and price and shares):
        raise ValueError(f"Yahoo did not return enough data to value {t} right now (free cash flow, price or share count is missing). Click Refresh in a minute.")
    if f0 <= 0:
        raise ValueError(f"{t} has negative free cash flow ({f0 / 1e6:,.0f}M), so a cash-flow valuation does not work yet. Type a positive starting cash flow in the box (in $ millions) to model a future year, or use the Peers tab.")
    w_sug, wd = wacc_estimate(t, m)
    rv = pick(r, 0)
    rr = (rv if rv is not None else w_sug) / 100
    revg, rev_words = sales_growth(t, m)
    gv = pick(g, 1)
    gg = (gv if gv is not None else (min(max(revg, 0), 20) if revg is not None else 8)) / 100
    tv = pick(gt, 2)
    gtt = (tv if tv is not None else 2.5) / 100
    if rr <= gtt:
        raise ValueError("WACC must be above terminal growth, otherwise the value is infinite.")
    if not -0.5 <= gg <= 1.0:
        raise ValueError("Use a growth rate between -50% and 100% a year.")
    netdebt = (m["debt"] or 0) - (m["cash"] or 0)
    ev = dcf_value(f0, gg, rr, gtt)
    fv = (ev - netdebt) / shares
    up = (fv / price - 1) * 100
    pv_years = dcf_value(f0, gg, rr, gtt) - (lambda cf: cf * (1 + gtt) / (rr - gtt) / (1 + rr) ** 10)(
        f0 * np.prod([1 + (gg if y <= 5 else gg + (gtt - gg) * (y - 5) / 5) for y in range(1, 11)]))
    term_share = (1 - pv_years / ev) * 100 if ev > 0 else None
    k = [kpi("Fair value / share", fv), kpi("Price", price), kpi("Upside", up, "spct1"), kpi("WACC used", rr * 100, "pct1"),
         kpi("Growth yrs 1-5", gg * 100, "spct1"), kpi("Terminal growth", gtt * 100, "pct1"), kpi("Starting FCF", f0, "big")]
    ws = sorted({round(rr * 100 + d, 1) for d in (-2, -1, 0, 1, 2)})
    gs = sorted({round(gg * 100 + d, 1) for d in (-10, -5, 0, 5, 10)})
    grid_rows = []
    for w_ in ws:
        row = {"w": f"WACC {w_:g}%", "_cls": "total" if abs(w_ - rr * 100) < 1e-6 else ""}
        for g_ in gs:
            row[f"g{g_}"] = (dcf_value(f0, g_ / 100, w_ / 100, gtt) - netdebt) / shares if w_ / 100 > gtt else None
        grid_rows.append(row)
    gcols = [("w", "", "text")] + [(f"g{g_}", f"Growth {g_:g}%", "num2") for g_ in gs]
    tgs = [1.5, 2.0, 2.5, 3.0, 3.5]
    trow = [{"gt": f"Terminal {x:g}%", "v": (dcf_value(f0, gg, rr, x / 100) - netdebt) / shares, "_cls": "total" if abs(x - gtt * 100) < 1e-6 else ""} for x in tgs if x / 100 < rr]
    for x in trow:
        x["up"] = (x["v"] / price - 1) * 100
    f_ = form("{t} DCF {r} {g} {gt} {fcf}", [("r", "WACC %", f"{rr * 100:g}"), ("g", "FCF growth, years 1-5 %", f"{gg * 100:g}"),
                                             ("gt", "Terminal growth %", f"{gtt * 100:g}"), ("fcf", "Starting FCF, $M (blank = last 12 months)", f"{fcf_in:g}" if fcf_in else "")], "Calculate fair value")
    notes = [f"At a {rr * 100:g}% WACC and {gg * 100:g}% growth, {t} is worth about {fv:,.2f} a share, {abs(up):.0f}% {'above' if up >= 0 else 'below'} today's price."]
    if gv is None and revg is not None and revg > 20:
        notes.append(f"Default growth is capped at 20% a year ({rev_words} grew {revg:.0f}%). If you expect faster growth to last, type your own number in the box.")
    try:
        imp = dcf_reverse(t, "", str(rr * 100), str(gtt * 100))
        ig = next((k_["v"] for k_ in imp.get("kpis", []) if k_["k"] == "Implied 5y FCF growth"), None)
        if ig is not None:
            notes.append(f"Another way to read it: today's price makes sense if free cash flow grows about {ig:.0f}% a year for 5 years, then slows. "
                         f"Ask yourself whether that is more or less likely than {gg * 100:g}%.")
    except Exception:
        pass
    if term_share is not None and term_share > 75:
        notes.append(f"{term_share:.0f}% of this value comes from after year 10, so small changes to WACC or terminal growth move it a lot. Check the grid.")
    if m.get("fx_note"):
        notes.append(m["fx_note"])
    sug = (f"Suggested WACC {w_sug:g}%: 10-year Treasury {wd['rf']:.2f}% + beta {wd['beta']:.2f} x {wd['erp']:g}% equity risk premium = {wd['ke']:.1f}% cost of equity, "
           f"blended with {wd['kd']:.1f}% after-tax cost of debt ({wd['we']:.0f}% equity weight). Default growth is how much {rev_words.rstrip(',')} grew, capped at 0 to 20%.")
    return {"title": f"{t} DCF", "sub": "fair value", "ctx": t, "kpis": k, "notes": notes,
            "tabs": [{"param": "mode", "options": ["Fair value", "What the price implies"], "current": "Fair value"}],
            "blocks": [f_, table(grid_rows, gcols, title="Fair value per share: WACC down, growth across"),
                       grid(table(trow, [("gt", "", "text"), ("v", "Fair value", "num2"), ("up", "vs price", "spct1")], title="Change terminal growth"),
                            {"type": "text", "title": "How this works", "text": "Free cash flow grows at your rate for 5 years, fades to the terminal rate by year 10, then grows at the terminal rate forever. "
                             "Everything is discounted at the WACC, net debt is subtracted, and the result is split across shares.\n\n" + sug})],
            "source": "Inputs from Yahoo Finance via yfinance (TTM free cash flow, debt, cash, shares, beta, 10-year yield). Math is local. An estimate, not a forecast or advice."}


def dcf_reverse(t="", a="", r="", gt="", **kw):
    t = T(t)
    ar = [num(x) for x in args(a)]
    m = metrics(t)
    revg, rev_words = sales_growth(t, m)
    r = (num(r) or (ar[0] if len(ar) > 0 and ar[0] else 9.0)) / 100
    gt = (num(gt) if num(gt) is not None else (ar[1] if len(ar) > 1 and ar[1] is not None else 2.5)) / 100
    dcf_guard(t, m)
    fcf, price, shares = m["fcf"], m["price"], m["mcap"] / m["price"] if m["mcap"] and m["price"] else m["shares"]
    if not fcf:
        fcf = (fcf_ttm(t) or 0) * fx_rate(info(t).get("financialCurrency"), info(t).get("currency")) or None
    if not (fcf and price and shares):
        raise ValueError(f"Yahoo did not return enough data to value {t} right now (free cash flow, price or share count is missing). Click Refresh in a minute, or try the Peers tab.")
    if fcf <= 0:
        raise ValueError(f"{t} has negative free cash flow ({fcf / 1e6:,.0f}M). This valuation method only works for companies that already produce cash. Try the Peers or Estimates tab instead.")
    if r <= gt:
        raise ValueError("Discount rate must be above terminal growth.")
    netdebt = (m["debt"] or 0) - (m["cash"] or 0)
    target = price * shares + netdebt
    g = implied_growth(fcf, target, r, gt)
    sens = [{"r": rr * 100, "g": implied_growth(fcf, target, rr, gt), "_cls": "total" if abs(rr - r) < 1e-9 else ""} for rr in (0.07, 0.08, 0.09, 0.10, 0.11, 0.12)]
    if not any(abs(x["r"] / 100 - r) < 1e-9 for x in sens):
        sens.append({"r": r * 100, "g": g, "_cls": "total"})
        sens.sort(key=lambda x: x["r"])
    scen = []
    for gg in (0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30):
        ev = dcf_value(fcf, gg, r, gt)
        ps = (ev - netdebt) / shares
        scen.append({"g": gg * 100, "ev": ev, "ps": ps, "up": (ps / price - 1) * 100})
    xs = [x / 100 for x in range(-5, 41)]
    curve = chart([{"type": "scatter", "x": [x * 100 for x in xs], "y": [(dcf_value(fcf, x, r, gt) - netdebt) / shares for x in xs], "line": {"color": AMBER, "width": 2}, "name": "DCF value"},
                   {"type": "scatter", "x": [-5, 40], "y": [price, price], "line": {"color": WHITE, "dash": "dot", "width": 1}, "name": "Price"}],
                  {"xaxis": {"title": "FCF growth, years 1 to 5 (%)"}, "yaxis": {"title": "Value per share"}, "showlegend": True,
                   "legend": {"orientation": "h", "y": 1.1}}, 320, "Value per share by growth rate")
    k = [kpi("Implied 5y FCF growth", g, "spct1"), kpi("Price", price), kpi("FCF (TTM)", fcf, "big"), kpi("FCF yield", fcf / (price * shares) * 100, "pct1"),
         kpi("Actual revenue growth", revg, "spct1"), kpi("Discount rate", r * 100, "pct1"), kpi("Terminal growth", gt * 100, "pct1")]
    notes = ["This is an estimate, not a forecast. Model: free cash flow grows at one rate for 5 years, fades to the terminal rate by year 10, then continues forever."]
    if g is None:
        notes.append("No growth rate between -50% and +150% matches the price at this discount rate.")
    notes.insert(0, f"In plain words: at today's price, the market is paying for free cash flow to grow about {g:.0f}% a year for five years."
                    f" {rev_words[0].upper() + rev_words[1:]} grew {revg:.0f}%." if g is not None and revg is not None else "The table shows what growth today's price assumes.")
    return {"title": f"{t} DCF", "sub": "reverse DCF", "ctx": t, "kpis": k, "notes": notes,
            "blocks": [form("{t} DCF IMPLIED {r} {gt}", [("r", "Discount rate %", f"{r * 100:g}"), ("gt", "Terminal growth %", f"{gt * 100:g}")], "Recalculate"),
                       grid(table(sens, [("r", "Discount rate %", "num1"), ("g", "Implied 5y growth %", "spct1")], "What the price implies"),
                            table(scen, [("g", "If FCF grows %", "num0"), ("ps", "Value/share", "num2"), ("up", "vs price", "spct1")], "What growth is worth")), curve],
            "source": "Inputs from Yahoo Finance via yfinance (TTM free cash flow, debt, cash, shares). Math is local."}


# ------------------------------------------------------------------ EE: estimates and earnings
@fn("ee", "Analyst estimates, earnings surprises, price targets, rating changes", "AAPL EE")
def ee(t="", a="", **kw):
    t = T(t)
    tk = yft(t)

    def grab(name):
        try:
            v = getattr(tk, name)
            return v if v is not None and len(v) else None
        except Exception as e:
            no_answer(e)
            return None

    def load():
        from concurrent.futures import ThreadPoolExecutor
        groups = (("earnings_estimate", "revenue_estimate", "eps_trend"), ("earnings_history",), ("recommendations",), ("upgrades_downgrades",), ("analyst_price_targets",))
        with ThreadPoolExecutor(5) as ex:  # each group is one download, so ask for all five at once
            return {k_: v for part in ex.map(lambda g_: {n_: grab(n_) for n_ in g_}, groups) for k_, v in part.items()}
    d = cached(("ee", t), 1800, load)
    blocks, k = [], []
    pt = d.get("analyst_price_targets")
    if isinstance(pt, dict):
        cur = num(pt.get("current"))
        for nm, key in (("Price", "current"), ("Target mean", "mean"), ("Target median", "median"), ("Target high", "high"), ("Target low", "low")):
            k.append(kpi(nm, num(pt.get(key))))
        if cur and num(pt.get("mean")):
            k.append(kpi("Upside to mean", (num(pt["mean"]) / cur - 1) * 100, "spct1"))
    PER = {"0q": "This quarter", "+1q": "Next quarter", "0y": "This year", "+1y": "Next year", "0m": "This month", "-1m": "1 month ago",
           "-2m": "2 months ago", "-3m": "3 months ago"}
    REN = {"period": "Period", "avg": "Average", "low": "Low", "high": "High", "yearAgoEps": "Year-ago EPS", "yearAgoRevenue": "Year-ago revenue",
           "numberOfAnalysts": "Analysts", "growth": "Growth", "quarter": "Quarter", "epsActual": "Actual EPS", "epsEstimate": "Expected EPS",
           "epsDifference": "Difference", "surprisePercent": "Surprise", "strongBuy": "Strong buy", "buy": "Buy", "hold": "Hold", "sell": "Sell",
           "strongSell": "Strong sell", "GradeDate": "Date", "ToGrade": "New rating", "FromGrade": "Old rating", "priceTargetAction": "Target change",
           "currentPriceTarget": "New target", "priorPriceTarget": "Old target"}
    FM = {"growth": "spct1x", "surprisePercent": "spct1x", "numberOfAnalysts": "num0", "strongBuy": "num0", "buy": "num0", "hold": "num0", "sell": "num0", "strongSell": "num0"}
    ACT = {"up": "Upgrade", "down": "Downgrade", "main": "Maintains", "init": "Initiates", "reit": "Reiterates"}

    def tidy(df, title, n=40):
        if df is None:
            return None
        df = df.reset_index() if df.index.name or not isinstance(df.index, pd.RangeIndex) else df.copy()
        df.columns = [str(c) for c in df.columns]
        df = df.drop(columns=[c for c in ("methodology", "index") if c in df.columns])
        if "period" in df.columns:
            df["period"] = df["period"].map(lambda v: PER.get(str(v), v))
        if "Action" in df.columns:
            df["Action"] = df["Action"].map(lambda v: ACT.get(str(v), v))
        return df_table(df.head(n), title, fmts=FM, rename=REN, max_rows=n)
    blocks.append(grid(tidy(d.get("earnings_estimate"), "Profit per share (EPS) expected"), tidy(d.get("revenue_estimate"), "Revenue expected")))
    b_ = tidy(d.get("earnings_history"), "Did they beat expectations? Last four reports")
    if b_:
        blocks.append(b_)
    blocks.append(grid(tidy(d.get("recommendations"), "How many analysts say buy, hold or sell"), tidy(d.get("upgrades_downgrades"), "Recent rating changes", 25)))
    blocks = [b for b in blocks if b and (b.get("type") != "grid" or b["blocks"])]
    if not blocks:
        blocks = [{"type": "text", "text": "No analyst data returned for this ticker."}]
    return {"title": f"{t} EE", "sub": "estimates and earnings", "ctx": t, "kpis": k, "blocks": blocks,
            "source": "Yahoo Finance via yfinance. Free consensus data, coverage is thin for small caps."}


# ------------------------------------------------------------------ INS / HDS: ownership
@fn("ins", "Insider buying and selling", "AAPL INS")
def ins(t="", a="", **kw):
    t = T(t)
    tk = yft(t)

    def g(name):
        try:
            v = getattr(tk, name)
            return v if v is not None and len(v) else None
        except Exception as e:
            no_answer(e)
            return None
    d = cached(("ins", t), 3600, lambda: {n_: g(n_) for n_ in ("insider_transactions", "insider_purchases", "insider_roster_holders")})
    blocks = []
    tx = d["insider_transactions"]
    if tx is not None:
        tx = tx.drop(columns=[c for c in ("URL", "Ownership") if c in tx.columns])
        order = [c for c in ("Start Date", "Insider", "Position", "Transaction", "Text", "Shares", "Value") if c in tx.columns]
        tx = tx[order + [c for c in tx.columns if c not in order]]
        said = [c for c in ("Text", "Transaction") if c in tx.columns]
        tx.insert(0, "Bought / Sold / Gift", [ins_kind(" ".join(str(v) for v in r)) for r in tx[said].fillna("").values])
        blocks.append(df_table(tx, "Recent transactions", max_rows=50, rename={"Start Date": "Date", "Text": "Detail"}))
    if d["insider_purchases"] is not None:
        x = d["insider_purchases"].copy()
        if "Shares" in x.columns:  # the last rows are shares of a whole, given as fractions
            pc_ = x.iloc[:, 0].astype(str).str.startswith("%")
            x["Shares"] = [None if num(v) is None else f"{num(v) * 100:.1f}%" if p_ else num(v) for v, p_ in zip(x["Shares"], pc_)]
        blocks.append(df_table(x, "Last 6 months, net activity", fmts={"Shares": "big", "Trans": "num0"}, rename={"Trans": "Trades"}))
    if d["insider_roster_holders"] is not None:
        r = d["insider_roster_holders"]
        blocks.append(df_table(r.drop(columns=[c for c in ("URL",) if c in r.columns]), "Insider roster"))
    if not blocks:
        blocks = [{"type": "text", "text": "Yahoo has no insider transactions on file for this company right now. The original SEC forms are under the Filings tab."}]
    return {"title": f"{t} INS", "sub": "insider transactions", "ctx": t, "blocks": blocks,
            "source": "Yahoo Finance via yfinance (compiled from SEC Forms 3, 4, 5). The original forms are under the Filings tab."}


def ins_kind(text):
    """What an insider did, from Yahoo's sentence about it."""
    s = text.lower()
    for word, label in (("gift", "Gift"), ("purchase", "Bought"), ("sale", "Sold"), ("award", "Given as pay"), ("grant", "Given as pay"),
                        ("exercise", "Used options"), ("conversion", "Used options")):
        if word in s:
            return label
    return "Other"


@fn("hds", "Top holders and short interest", "AAPL HDS")
def hds(t="", a="", **kw):
    t = T(t)
    tk = yft(t)

    def g(name):
        try:
            v = getattr(tk, name)
            return v if v is not None and len(v) else None
        except Exception as e:
            no_answer(e)
            return None
    ahead(("info", t), lambda: info(t))
    d = cached(("hds", t), 3600, lambda: {n_: g(n_) for n_ in ("institutional_holders", "mutualfund_holders", "major_holders")})
    i = info(t)
    ss, sp = num(i.get("sharesShort")), num(i.get("sharesShortPriorMonth"))
    k = [kpi("Held by insiders", pct(i.get("heldPercentInsiders")), "pct1"), kpi("Held by institutions", pct(i.get("heldPercentInstitutions")), "pct1"),
         kpi("Short % of float", pct(i.get("shortPercentOfFloat")), "pct1"), kpi("Shares short", ss, "big"),
         kpi("vs prior month", (ss / sp - 1) * 100 if ss and sp else None, "spct1"), kpi("Days to cover", num(i.get("shortRatio")), "num1"),
         kpi("Float", num(i.get("floatShares")), "big")]
    f = {"pctHeld": "pctx", "pctChange": "spct1x"}
    hren = {"Date Reported": "As of", "pctHeld": "% of company", "pctChange": "Change in position"}
    blocks = [df_table(d[n_], ttl, fmts=f, rename=hren) for n_, ttl in (("institutional_holders", "Top institutions"), ("mutualfund_holders", "Top funds")) if d[n_] is not None]
    if not blocks:
        blocks = [{"type": "text", "text": "No holder data returned."}]
    return {"title": f"{t} HDS", "sub": "holders and short interest", "ctx": t, "kpis": k, "blocks": blocks,
            "source": "Yahoo Finance via yfinance (13F filings and exchange short-interest reports, both lag by weeks)."}


# ------------------------------------------------------------------ OMON: options
@fn("omon", "Options chain, implied vol smile, put/call ratios", "AAPL OMON")
def omon(t="", a="", exp="", **kw):
    t0 = T(t)
    t = OPT_ALIAS.get(t0, t0)
    tk = yft(t)
    exps = cached(("exps", t), 3600, lambda: list(tk.options or []))
    if not exps:
        raise ValueError(f"No listed options for {t}")
    ar, now = args(a), et_now()
    exp = exp or next((e for e in exps if ar and e == ar[0]), None)
    if exp not in exps:
        exp = next((e for e in exps if opt_close(e) > now), exps[-1])

    def load():
        ch = tk.option_chain(exp)
        return ch.calls, ch.puts
    calls, puts = cached(("chain", t, exp), 300, load)
    spot = metrics(t)["price"] or float(daily(t)[0]["close"].iloc[-1])
    keep = ["strike", "bid", "ask", "lastPrice", "volume", "openInterest", "impliedVolatility"]
    side = lambda c_, p_: [[exp, 0, s_] + [num(x) or 0.0 for x in r_] for s_, d_ in (("C", c_), ("P", p_)) for r_ in d_[["strike", "openInterest", "volume", "impliedVolatility", "lastPrice", "bid", "ask"]].itertuples(index=False)]
    rows_, at, state = side(calls, puts), max((int(pd.to_datetime(d_["lastTradeDate"], utc=True).max().timestamp()) for d_ in (calls, puts) if "lastTradeDate" in d_ and len(d_) and d_["lastTradeDate"].notna().any()), default=0), "ok"
    if opt_quoted(rows_, spot):
        at = opt_asof(at)
    else:  # no quotes right now: the last chain from trading hours, when it has this expiry
        old = opt_saved(t)
        mine = [r_ for r_ in (old or {}).get("rows", []) if r_[0] == exp]
        if mine:
            rows_, at, spot, state = mine, old["at"], old["spot"], "saved"
            calls, puts = (pd.DataFrame([[r_[3], r_[8], r_[9], r_[7], r_[5], r_[4], r_[6]] for r_ in mine if r_[2] == s_], columns=keep) for s_ in "CP")
        else:
            state = "rough"
    c = calls[keep].rename(columns={k_: "c_" + k_ for k_ in keep if k_ != "strike"})
    p = puts[keep].rename(columns={k_: "p_" + k_ for k_ in keep if k_ != "strike"})
    m = pd.merge(c, p, on="strike", how="outer").sort_values("strike")
    for col in ("c_impliedVolatility", "p_impliedVolatility"):
        m[col] = m[col] * 100
    near = m[(m["strike"] >= spot * 0.8) & (m["strike"] <= spot * 1.2)]
    if len(near) > 44:
        near = near.iloc[(near["strike"] - spot).abs().argsort()[:44]].sort_values("strike")
    rows = near.to_dict("records")
    atm = float(near.iloc[(near["strike"] - spot).abs().argsort()[:1]]["strike"].iloc[0]) if len(near) else None
    for r_ in rows:
        if r_["strike"] == atm:
            r_["_cls"] = "total"
    coi, poi = calls["openInterest"].sum(), puts["openInterest"].sum()
    cv, pv = calls["volume"].sum(), puts["volume"].sum()
    arow = near[near["strike"] == atm]
    aiv = np.nanmean([arow["c_impliedVolatility"].iloc[0], arow["p_impliedVolatility"].iloc[0]]) if len(arow) else None
    days = (dt.date.fromisoformat(exp) - now.date()).days
    move, over = opt_sd(rows_, spot, exp), opt_close(exp) <= now
    k = [kpi("Spot", spot), kpi("Expires", day_text(exp), "text"), kpi("Days", days, "num0"), kpi("ATM IV", None if state == "rough" else aiv, "pct1"),
         kpi("Expected move by then \u00b1", None if over else move), kpi("Put/Call OI", poi / coi if coi else None), kpi("Put/Call volume", pv / cv if cv else None)]
    notes = [opt_when({"at": at, "state": state}) + (" These options have stopped trading." if over else "")]
    if move and not over:
        notes.append(f"The options that expire {day_text(exp)} price a move of about \u00b1{move / spot * 100:.1f}% by then: the price stays inside it about two times in three.")
    tabs_ = opt_buttons(exps, exp, now)
    x = near["strike"].tolist()
    smile = chart([{"type": "scatter", "x": x, "y": near["c_impliedVolatility"].tolist(), "name": "Calls IV", "line": {"color": UP}},
                   {"type": "scatter", "x": x, "y": near["p_impliedVolatility"].tolist(), "name": "Puts IV", "line": {"color": DN}}],
                  {"showlegend": True, "legend": {"orientation": "h", "y": 1.12}, "yaxis": {"ticksuffix": "%"},
                   "shapes": [{"type": "line", "x0": spot, "x1": spot, "yref": "paper", "y0": 0, "y1": 1, "line": {"color": AMBER, "dash": "dot"}}]}, 300, "Implied volatility by strike")
    oi = chart([{"type": "bar", "x": x, "y": near["c_openInterest"].tolist(), "name": "Call OI", "marker": {"color": UP}},
                {"type": "bar", "x": x, "y": (-near["p_openInterest"]).tolist(), "name": "Put OI", "marker": {"color": DN}}],
               {"barmode": "relative", "showlegend": True, "legend": {"orientation": "h", "y": 1.12}}, 300, "Open interest by strike")
    go = lambda r_, s_: f"{r_[s_ + '_ask']:,.2f}|{t} OPTION {s_.upper()}{r_['strike']:g} {exp}" if num(r_.get(s_ + "_ask")) and num(r_.get("strike")) else None
    for r_ in rows:  # the price to buy at opens the page about this one option
        r_["c_go"], r_["p_go"] = go(r_, "c"), go(r_, "p")
    cols = [("c_bid", "C bid", "num2"), ("c_go", "C ask", "cmdbtn"), ("c_volume", "C vol", "num0"), ("c_openInterest", "C OI", "num0"),
            ("c_impliedVolatility", "C IV%", "num1"), ("strike", "STRIKE", "num2"), ("p_impliedVolatility", "P IV%", "num1"),
            ("p_openInterest", "P OI", "num0"), ("p_volume", "P vol", "num0"), ("p_bid", "P bid", "num2"), ("p_go", "P ask", "cmdbtn")]
    notes.append("Tap a price under ask to see what that one option costs, what it needs and what you can lose.")
    return fut_page(t0, t, {"title": f"{t} OMON", "sub": "options monitor", "ctx": t, "when": notes[0], "kpis": k, "kpis_after": False, "notes": notes, "tabs": [{"param": "exp", "options": tabs_, "current": exp, "labels": {e: day_text(e) for e in tabs_}}],
            "blocks": [grid(smile, oi), table(rows, cols, "Chain, strikes within 20% of spot")],
            "source": "Yahoo Finance via yfinance, delayed. Expected move: from the price of the call plus the put nearest to the stock price."})


# ------------------------------------------------------------------ SCR: screens
SCREENS = {"GAINERS": "day_gainers", "LOSERS": "day_losers", "ACTIVE": "most_actives", "VALUE": "undervalued_large_caps",
           "GARP": "undervalued_growth_stocks", "TECHGROWTH": "growth_technology_stocks", "SMALLCAP": "aggressive_small_caps",
           "SHORTED": "most_shorted_stocks", "SMALLGAIN": "small_cap_gainers"}


@fn("scr", "Idea screens: gainers, losers, value, growth, most shorted", "SCR [GAINERS LOSERS ACTIVE VALUE GARP TECHGROWTH SMALLCAP SHORTED]", ticker=False, group="Markets")
def scr(t="", a="", screen="", **kw):
    ar = args(a)
    screen = (screen or (ar[0] if ar else "GARP")).upper()
    if screen not in SCREENS:
        screen = "GARP"

    def load():
        yf = _yf()
        res = yf.screen(SCREENS[screen], count=50)
        return res.get("quotes", []) if isinstance(res, dict) else []
    q = cached(("scr", screen), 300, load)
    rows = []
    for x in q:
        rows.append({"t": x.get("symbol"), "name": x.get("shortName") or x.get("longName"), "last": num(x.get("regularMarketPrice")),
                     "chg": num(x.get("regularMarketChangePercent")), "vol": num(x.get("regularMarketVolume")), "mcap": num(x.get("marketCap")),
                     "pe": num(x.get("trailingPE")), "fpe": num(x.get("forwardPE")), "y52": num(x.get("fiftyTwoWeekChangePercent")),
                     "rec": x.get("averageAnalystRating"), "_cmd": f"{x.get('symbol')} DES"})
    cols = [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("last", "Last", "num2"), ("chg", "1D %", "spct2"), ("vol", "Volume", "big"),
            ("mcap", "Mkt cap", "big"), ("pe", "P/E", "num1"), ("fpe", "Fwd P/E", "num1"), ("y52", "52w %", "spct1"), ("rec", "Analyst rating", "text")]
    return {"title": f"SCR {screen}", "sub": "screen", "tabs": [{"param": "screen", "options": list(SCREENS), "current": screen}],
            "notes": ["Screens are Yahoo's predefined lists, a starting point for ideas, not a recommendation. Click a row for the company snapshot."],
            "blocks": [table(rows, cols)] if rows else [{"type": "text", "text": "Screen returned nothing."}], "source": "Yahoo Finance screener via yfinance"}


# ------------------------------------------------------------------ NOTE: research notes
@fn("note", "Your research notes per ticker, saved on this PC", "AAPL NOTE [text to add]")
def note(t="", a="", text="", **kw):
    t = T(t)
    p = notes_dir() / (("".join(ch for ch in t if ch.isalnum() or ch in "-_.^=")) + ".md")
    add = (text or kw.get("raw") or "").strip()
    if len(add) > 2000:
        raise ValueError("Notes can be up to 2,000 characters at a time.")
    if add and p.exists() and p.stat().st_size > 200_000:
        raise ValueError("This note is full (200 KB). Start a new one on another ticker or trim it.")
    if add and not p.exists() and hosted() and sum(1 for _ in p.parent.glob("*.md")) >= 300:
        raise ValueError("You have notes on 300 tickers, the most an account holds.")
    if add:
        with p.open("a", encoding="utf-8") as f:
            f.write(f"- {dt.datetime.now():%Y-%m-%d %H:%M}  {add}\n")
    body = p.read_text(encoding="utf-8") if p.exists() else ""
    return {"title": f"{t} NOTE", "sub": "research notes", "ctx": t,
            "blocks": [form("{t} NOTE {text}", [("text", f"Write a note about {t}", "")], "Save note"),
                       {"type": "text", "text": body or "No notes yet.", "mono": True}], "source": "Saved to your account. Only you can see your notes." if uid() else f"Saved only on this PC, in data\\notes\\{p.name}"}


# ------------------------------------------------------------------ FA / CF / TXT: SEC filings
def has_identity():
    try:
        rt_config.edgar_identity()
        return True
    except Exception:
        return False


def company(t):
    from edgar import Company, set_identity
    set_identity(rt_config.edgar_identity())
    return Company(t)


def need_identity(title, sub, t):
    if uid():   # a member of a hosted site cannot edit settings.txt
        return {**sec_setup(title, sub), "ctx": t}
    return {"title": title, "sub": sub, "ctx": t, "blocks": [{"type": "text", "title": "One-time setup needed", "text":
            "The SEC asks every program that reads its filings to say who is asking.\n\n"
            "1. Open the research-terminal folder and open settings.txt in Notepad.\n"
            "2. Change the line  EDGAR_IDENTITY=Your Name you@example.com  to your own name and email.\n"
            "3. Save, then click the refresh arrow on this panel. No restart needed."}], "source": "SEC EDGAR"}


STMT = {"IS": "Income statement", "BS": "Balance sheet", "CF": "Cash flow statement"}


def fa_sec(t, stmt, freq):
    c = company(t)
    f = {"IS": c.income_statement, "BS": c.balance_sheet, "CF": c.cash_flow_statement}[stmt]
    if freq == "QUARTERLY":
        try:
            s = f(periods=8, annual=False)
        except TypeError:
            s = f(periods=8, period="quarterly")
    else:
        s = f(periods=5)
    if s is None:
        raise ValueError("no statement")
    df = s.to_dataframe()
    meta = {"label", "depth", "is_abstract", "is_total", "section", "confidence"}
    pcols = [c_ for c_ in df.columns if c_ not in meta]
    rows = []
    for concept, r in df.iterrows():
        vals = {p_: num(r[p_]) for p_ in pcols}
        ab = bool(r.get("is_abstract", False))
        if not ab and all(v is None for v in vals.values()):
            continue
        rows.append({"label": str(r.get("label", concept)), "_indent": int(r.get("depth", 0) or 0),
                     "_cls": "abs" if ab else ("total" if bool(r.get("is_total", False)) else ""), "_concept": str(concept), **vals})
    return rows, pcols, getattr(c, "name", t), "SEC EDGAR XBRL via edgartools"


YF_ORDER = {
    "IS": ["Total Revenue", "Operating Revenue", "Cost Of Revenue", "Gross Profit", "Research And Development", "Selling General And Administration", "Operating Expense",
           "Operating Income", "Interest Expense", "Other Income Expense", "Pretax Income", "Tax Provision", "Net Income", "EBITDA", "Basic EPS", "Diluted EPS",
           "Diluted Average Shares"],
    "BS": ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments", "Accounts Receivable", "Inventory", "Current Assets", "Net PPE",
           "Goodwill And Other Intangible Assets", "Total Assets", "Accounts Payable", "Current Debt", "Current Liabilities", "Long Term Debt", "Total Debt",
           "Total Liabilities Net Minority Interest", "Retained Earnings", "Stockholders Equity", "Net Debt", "Working Capital", "Ordinary Shares Number"],
    "CF": ["Net Income From Continuing Operations", "Depreciation And Amortization", "Stock Based Compensation", "Change In Working Capital", "Operating Cash Flow",
           "Capital Expenditure", "Free Cash Flow", "Investing Cash Flow", "Repurchase Of Capital Stock", "Cash Dividends Paid", "Issuance Of Debt", "Repayment Of Debt",
           "Financing Cash Flow", "End Cash Position"]}


def fa_yahoo(t, stmt, freq):
    ahead(("info", t), lambda: info(t))
    tk = yft(t)
    attr = {"IS": "income_stmt", "BS": "balance_sheet", "CF": "cashflow"}[stmt]
    df = getattr(tk, ("quarterly_" if freq == "QUARTERLY" else "") + attr)
    if df is None or df.empty:
        raise ValueError(f"No {STMT[stmt].lower()} for {t}")
    df = df.iloc[:, :8 if freq == "QUARTERLY" else 5]
    df = df.loc[:, df.notna().mean() > 0.5]
    pcols = [pd.Timestamp(c_).strftime("%Y-%m-%d") for c_ in df.columns]
    df.columns = pcols
    order = YF_ORDER[stmt]
    if stmt == "IS" and "Total Revenue" in df.index and "Operating Revenue" in df.index:
        df = df.drop(index="Operating Revenue")
    totals = {"Total Revenue", "Operating Revenue", "Gross Profit", "Operating Income", "Net Income", "EBITDA", "Total Assets", "Total Liabilities Net Minority Interest",
              "Stockholders Equity", "Operating Cash Flow", "Free Cash Flow", "Pretax Income", "Investing Cash Flow", "Financing Cash Flow"}
    idx = [x for x in order if x in df.index] + [x for x in df.index if x not in order]
    rows = []
    for ix in idx:
        r = df.loc[ix]
        vals = {p_: num(r[p_]) for p_ in pcols}
        if all(v is None for v in vals.values()):
            continue
        rows.append({"label": str(ix), "_indent": 0 if str(ix) in order else 1, "_cls": "total" if str(ix) in totals else "", "_concept": str(ix).replace(" ", ""), **vals})
    return rows, pcols, info(t).get("shortName") or t, "Yahoo Finance via yfinance"


@fn("fa", "Financial statements: income, balance sheet, cash flow", "AAPL FA [IS BS CF]")
def fa(t="", a="", stmt="", freq="ANNUAL", src="", **kw):
    t = T(t)
    ar = args(a)
    stmt = (stmt or next((x for x in ar if x in STMT), "IS")).upper()
    freq = (freq or "ANNUAL").upper()
    src = (src or ("SEC" if has_identity() else "YAHOO")).upper()
    notes = []
    if src == "SEC" and not has_identity():
        src = "YAHOO"
        notes.append("SEC source needs your name and email in settings.txt (EDGAR_IDENTITY). Showing Yahoo's version of the statements meanwhile.")

    def load():
        if src == "SEC":
            try:
                return fa_sec(t, stmt, freq)
            except Exception as e:
                r_ = fa_yahoo(t, stmt, freq)
                return r_[0], r_[1], r_[2], r_[3] + " (the SEC did not answer just now)"
        return fa_yahoo(t, stmt, freq)
    ahead(("info", t), lambda: info(t))
    rows, pcols, name, source = cached(("fa3", t, stmt, freq, src), 3600, load)
    fin = cur_iso(info(t).get("financialCurrency") or "USD")
    blocks = []
    if stmt == "IS":
        def find(keys):
            for r in rows:
                if r["_concept"] in keys or r["label"] in keys:
                    return r
        rev = find({"RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "TotalRevenue", "Total Revenue", "OperatingRevenue"})
        ni = find({"NetIncomeLoss", "NetIncome", "Net Income (Loss) Attributable to Parent", "Net Income"})
        if rev and ni:
            xs = list(reversed(pcols))
            blocks.append(chart([{"type": "bar", "x": xs, "y": [rev.get(p_) for p_ in xs], "name": "Revenue", "marker": {"color": AMBER}},
                                 {"type": "bar", "x": xs, "y": [ni.get(p_) for p_ in xs], "name": "Net income", "marker": {"color": WHITE}}],
                                {"barmode": "group", "showlegend": True, "legend": {"orientation": "h", "y": 1.15}, "xaxis": {"type": "category"}}, 240))
    blocks.append(table(rows, [("label", f"{name} · {STMT[stmt]}", "text")] + [(p_, p_, "fin") for p_ in pcols]))
    return {"title": f"{t} FA", "sub": STMT[stmt].lower(), "ctx": t, "notes": notes,
            "tabs": [{"param": "stmt", "options": list(STMT), "current": stmt}, {"param": "freq", "options": ["ANNUAL", "QUARTERLY"], "current": freq},
                     {"param": "src", "options": ["SEC", "YAHOO"], "current": src}],
            "cur": "" if fin == "USD" else cur_words(fin), "blocks": blocks,
            "source": f"{'USD millions' if fin == 'USD' else 'In millions of ' + cur_words(fin)}, except per-share figures. {source}"}


@fn("cf", "Company filings with links to the documents", "AAPL CF [10-K 10-Q 8-K 4]")
def cf(t="", a="", form="", **kw):
    t = T(t)
    if not has_identity():
        return need_identity(f"{t} CF", "filings", t)
    form = (form or " ".join(args(a))).upper().strip()
    if form == "ALL":
        form = ""

    def load():
        c = company(t)
        f = c.get_filings(form=form) if form else c.get_filings()
        df = f.head(50).to_pandas()
        cik = int(c.cik)
        rows = []
        for _, r in df.iterrows():
            acc = str(r["accession_number"])
            doc = r.get("primaryDocument") or ""
            base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
            rows.append({"date": str(r["filing_date"])[:10], "form": r["form"], "desc": r.get("primaryDocDescription") or "",
                         "report": str(r.get("reportDate") or "")[:10], "url": base + doc if doc else base})
        return rows, getattr(c, "name", t)
    rows, name = cached(("cf", t, form), 600, load)
    return {"title": f"{t} CF", "sub": f"filings · {name}", "ctx": t, "tabs": [{"param": "form", "options": ["ALL", "10-K", "10-Q", "8-K", "4", "DEF 14A", "13F-HR"], "current": form or "ALL"}],
            "blocks": [table(rows, [("date", "Filed", "text"), ("form", "Form", "text"), ("desc", "Description", "text"), ("report", "Period", "text"), ("url", "Document", "link")])],
            "source": "SEC EDGAR via edgartools"}


TXT_SECTIONS = {"BUS": ("business", "Item 1. Business"), "RISK": ("risk_factors", "Item 1A. Risk factors"), "MDA": ("management_discussion", "Item 7. MD&A")}


@fn("txt", "Read or search the latest 10-K: business, risk factors, MD&A", "AAPL TXT [BUS RISK MDA] [keyword]")
def txt(t="", a="", section="", q="", **kw):
    t = T(t)
    if not has_identity():
        return need_identity(f"{t} TXT", "10-K text", t)
    ar = args(a)
    section = (section or next((x for x in ar if x in TXT_SECTIONS), "RISK")).upper()
    q = (q or " ".join(x for x in ar if x not in TXT_SECTIONS)).strip().lower()

    def load():
        f = company(t).latest("10-K")
        obj = f.obj()
        out = {}
        broke = False
        for k_, (attr, _) in TXT_SECTIONS.items():
            try:
                out[k_] = str(getattr(obj, attr) or "")
            except Exception:
                out[k_], broke = "", True
        got = out, str(getattr(f, "filing_date", ""))[:10]
        if broke:
            raise Half(got, 600)
        return got
    secs, filed = cached(("txt", t), 86400, load)
    body = secs.get(section) or ""
    notes = []
    if q:
        paras = [p_.strip() for p_ in body.split("\n") if q in p_.lower() and len(p_.strip()) > 40]
        notes.append(f"{len(paras)} paragraphs mention \"{q}\" in {TXT_SECTIONS[section][1]}.")
        body = "\n\n".join(paras[:40]) or "No matches."
    elif len(body) > 60000:
        body = body[:60000] + "\n\n[truncated, open the filing with " + t + " CF 10-K for the rest]"
    return {"title": f"{t} TXT", "sub": f"10-K filed {filed} · {TXT_SECTIONS[section][1]}", "ctx": t, "notes": notes,
            "tabs": [{"param": "section", "options": list(TXT_SECTIONS), "current": section}], "params": {"q": q},
            "blocks": [form("{t} TXT " + section + " {q}", [("q", "Find a word or phrase in this section", q)], "Search"),
                       {"type": "text", "text": body or "Section not found in this filing."}], "source": "SEC EDGAR via edgartools"}


# ------------------------------------------------------------------ YCRV: Treasury curve
TENORS = ["1 Mo", "1.5 Month", "2 Mo", "3 Mo", "4 Mo", "6 Mo", "1 Yr", "2 Yr", "3 Yr", "5 Yr", "7 Yr", "10 Yr", "20 Yr", "30 Yr"]


def tsy():
    def year(y):
        url = f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all"
        r = requests.get(url, params={"type": "daily_treasury_yield_curve", "field_tdr_date_value": str(y), "page": "", "_format": "csv"}, timeout=30, headers=UA)
        r.raise_for_status()
        if "Date" not in r.text[:300]:
            raise ValueError("not the yield table")
        return r.text

    def load():
        y = dt.date.today().year
        out = []
        for yr in (y, y - 1, y - 2):
            try:
                out.append(year(yr))
            except Exception:
                pass
        if not out:
            raise RuntimeError("Treasury yield data unavailable")
        return out
    frames = [pd.read_csv(io.StringIO(x)) for x in cached(("tsy",), 1800, load, disk=True)]
    df = pd.concat(frames)
    df["Date"] = pd.to_datetime(df["Date"])
    return df.sort_values("Date").drop_duplicates("Date").reset_index(drop=True)


@fn("ycrv", "US Treasury yield curve, spreads and history", "US YCRV", ticker=False, group="Macro")
def ycrv(t="", a="", **kw):
    df = tsy()
    ten = [c for c in TENORS if c in df.columns]
    last = df.iloc[-1]

    def pick(days):
        sub = df[df["Date"] <= last["Date"] - pd.Timedelta(days=days)]
        return sub.iloc[-1] if len(sub) else None
    curves = [(n_, r) for n_, r in (("Latest", last), ("1 week ago", pick(7)), ("1 month ago", pick(30)), ("1 year ago", pick(365))) if r is not None]
    cols = [AMBER, WHITE, GREY, "#5a554c"]
    c1 = chart([{"type": "scatter", "mode": "lines+markers", "x": ten, "y": [num(r[c]) for c in ten], "name": f"{n_} ({r['Date'].date()})",
                 "line": {"color": cols[i], "width": 3 if i == 0 else 1.5}} for i, (n_, r) in enumerate(curves)],
               {"showlegend": True, "legend": {"orientation": "h", "y": -0.2}, "yaxis": {"ticksuffix": "%"}, "xaxis": {"type": "category"}, "margin": {"b": 80}}, 380, "Par yield curve")
    h = df.tail(504)
    hx = [d.strftime("%Y-%m-%d") for d in h["Date"]]
    c2 = chart([{"type": "scatter", "x": hx, "y": h["2 Yr"].tolist(), "name": "2Y", "line": {"color": WHITE}},
                {"type": "scatter", "x": hx, "y": h["10 Yr"].tolist(), "name": "10Y", "line": {"color": AMBER}},
                {"type": "scatter", "x": hx, "y": ((h["10 Yr"] - h["2 Yr"]) * 100).round(1).tolist(), "name": "2s10s (bp, right)", "yaxis": "y2", "line": {"color": GREY, "dash": "dot"}}],
               {"showlegend": True, "legend": {"orientation": "h", "y": -0.2}, "yaxis": {"ticksuffix": "%"},
                "yaxis2": {"overlaying": "y", "side": "right", "showgrid": False}, "margin": {"b": 80, "r": 50}}, 380, "2Y and 10Y, two years")
    sp = lambda a_, b_: (float(last[a_]) - float(last[b_])) * 100
    wk = pick(7)
    k = [kpi("2Y", float(last["2 Yr"]), "pct2"), kpi("10Y", float(last["10 Yr"]), "pct2"), kpi("30Y", float(last["30 Yr"]), "pct2"),
         kpi("2s10s bp", sp("10 Yr", "2 Yr"), "snum0"), kpi("3m10y bp", sp("10 Yr", "3 Mo"), "snum0"), kpi("5s30s bp", sp("30 Yr", "5 Yr"), "snum0")]
    if wk is not None:
        k.append(kpi("10Y 1w chg bp", (float(last["10 Yr"]) - float(wk["10 Yr"])) * 100, "snum0"))
    rows = [{"name": f"{n_}  {r['Date'].date()}", **{c: num(r[c]) for c in ten}} for n_, r in curves]
    if len(curves) > 1:
        rows.append({"name": "Change vs 1 week (bp)", "_cls": "abs", **{c: (num(last[c]) - num(curves[1][1][c])) * 100 if num(last[c]) is not None and num(curves[1][1][c]) is not None else None for c in ten}})
    return {"title": "US YCRV", "sub": f"Treasury yield curve · {last['Date'].date()}", "kpis": k,
            "blocks": [grid(c1, c2), table(rows, [("name", "Curve", "text")] + [(c, c, "num2") for c in ten])], "source": "U.S. Treasury daily par yield curve"}


# ------------------------------------------------------------------ ECO: rates, inflation, jobs
def bls(series_ids):
    def load():
        y = dt.date.today().year
        r = requests.post("https://api.bls.gov/publicAPI/v1/timeseries/data/", json={"seriesid": series_ids, "startyear": str(y - 9), "endyear": str(y)}, timeout=40, headers=UA)
        r.raise_for_status()
        j = r.json()
        if j.get("status") != "REQUEST_SUCCEEDED":
            raise RuntimeError("BLS: " + "; ".join(j.get("message", []))[:300])
        out = {}
        for s in j["Results"]["series"]:
            pts = sorted((f"{d['year']}-{d['period'][1:]}-01", float(d["value"])) for d in s["data"]
                         if d["period"].startswith("M") and d["period"] != "M13" and d["value"] not in ("-", ""))
            out[s["seriesID"]] = pts
        return out
    return cached(("bls", tuple(series_ids)), 12 * 3600, load, disk=True)


def fred(series):
    def load():
        r = requests.get("https://api.stlouisfed.org/fred/series/observations", params={"series_id": series, "api_key": os.environ.get("FRED_API_KEY", "").strip(),
                                                                                         "file_type": "json", "observation_start": "2012-01-01"}, timeout=30, headers=UA)
        r.raise_for_status()
        return [(o["date"], float(o["value"])) for o in r.json()["observations"] if o["value"] not in (".", "")]
    return cached(("fred", series), 6 * 3600, load, disk=True)


def effr():
    def load():
        end = dt.date.today()
        try:
            r = requests.get("https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json",
                             params={"startDate": (end - dt.timedelta(days=3660)).isoformat(), "endDate": end.isoformat()}, timeout=30, headers=UA)
            r.raise_for_status()
        except Exception:
            r = requests.get("https://markets.newyorkfed.org/api/rates/unsecured/effr/last/500.json", timeout=30, headers=UA)
            r.raise_for_status()
        return sorted((x["effectiveDate"], float(x["percentRate"])) for x in r.json()["refRates"])
    return cached(("effr2",), 6 * 3600, load, disk=True)


@fn("eco", "Rates, inflation and jobs", "US ECO [3Y 5Y 10Y]", ticker=False, group="Macro")
def eco(t="", a="", win="", **kw):
    ar = args(a)
    win = (win or next((x for x in ar if x in ("1Y", "3Y", "5Y", "10Y")), "3Y")).upper()
    rt_config.load_env()
    key = bool(os.environ.get("FRED_API_KEY", "").strip())
    notes, panels = [], []

    def S_(pts):
        return pd.Series([v for _, v in pts], index=pd.to_datetime([d for d, _ in pts]))
    yoy = lambda s: ((s / s.shift(12, freq="MS") - 1) * 100).dropna()  # by date: October 2025 was never published, so "12 rows up" is a wrong month

    def add(title, unit, f, src, kind="line"):
        try:
            s = f()
            if s is not None and len(s):
                panels.append((title, unit, s, src, kind))
        except Exception as e:
            loop_log(f"eco {title}", e)
            notes.append(f"{title} did not load just now.")
    if key:
        add("Fed funds effective rate", "%", lambda: S_(fred("DFF")), "FRED DFF")
        add("10Y Treasury yield", "%", lambda: S_(fred("DGS10")), "FRED DGS10")
        add("CPI inflation, YoY", "%", lambda: yoy(S_(fred("CPIAUCNS"))), "FRED CPIAUCNS")
        add("Core CPI, YoY", "%", lambda: yoy(S_(fred("CPILFENS"))), "FRED CPILFENS")
        add("Core PCE, YoY", "%", lambda: yoy(S_(fred("PCEPILFE"))), "FRED PCEPILFE")
        add("Unemployment rate", "%", lambda: S_(fred("UNRATE")), "FRED UNRATE")
        add("Nonfarm payrolls, monthly change", "k", lambda: S_(fred("PAYEMS")).diff().dropna(), "FRED PAYEMS", "bar")
        add("Initial jobless claims", "", lambda: S_(fred("ICSA")), "FRED ICSA")
        add("Real GDP growth, QoQ annualized", "%", lambda: S_(fred("A191RL1Q225SBEA")), "FRED A191RL1Q225SBEA", "bar")
    else:
        notes.append("No FRED key in settings.txt, so this reads the primary sources FRED republishes (NY Fed, Treasury, BLS). A free FRED key adds core PCE, jobless claims and GDP.")
        add("Fed funds effective rate", "%", lambda: S_(effr()), "New York Fed EFFR")
        add("10Y Treasury yield", "%", lambda: tsy().set_index("Date")["10 Yr"], "U.S. Treasury")
        try:
            b = bls(["CUUR0000SA0", "CUUR0000SA0L1E", "LNS14000000", "CES0000000001", "CES0500000003"])
            add("CPI inflation, YoY", "%", lambda: yoy(S_(b["CUUR0000SA0"])), "BLS CUUR0000SA0")
            add("Core CPI, YoY", "%", lambda: yoy(S_(b["CUUR0000SA0L1E"])), "BLS CUUR0000SA0L1E")
            add("Unemployment rate", "%", lambda: S_(b["LNS14000000"]), "BLS LNS14000000")
            add("Nonfarm payrolls, monthly change", "k", lambda: S_(b["CES0000000001"]).diff().dropna(), "BLS CES0000000001", "bar")
            add("Average hourly earnings, YoY", "%", lambda: yoy(S_(b["CES0500000003"])), "BLS CES0500000003")
        except Exception as e:
            loop_log("eco bls", e)
            notes.append("Inflation and jobs (BLS) did not load just now.")
    years = int(win[:-1])
    k, charts = [], []
    for title, unit, s, src, kind in panels:
        s = s.dropna()
        w = s[s.index >= s.index[-1] - pd.DateOffset(years=years)]
        lastv = float(s.iloc[-1])
        k.append(kpi(title.split(",")[0], lastv, "pct2" if unit == "%" else "snum0" if unit == "k" else "big"))
        tr = {"type": "bar" if kind == "bar" else "scatter", "x": [d.strftime("%Y-%m-%d") for d in w.index], "y": w.round(3).tolist()}
        if kind == "bar":
            tr["marker"] = {"color": [UP if v >= 0 else DN for v in w]}
        else:
            tr["line"] = {"color": AMBER, "width": 2}
        charts.append(chart([tr], {"yaxis": {"ticksuffix": "%" if unit == "%" else ""}}, 230, f"{title} · {lastv:,.2f}{unit if unit in ('%', 'k') else ''} · {s.index[-1].date()} · {src}"))
    blocks = [grid(*charts[i:i + 2]) for i in range(0, len(charts), 2)]
    return {"title": "US ECO", "sub": "rates, inflation, jobs", "kpis": k[:7], "notes": notes, "tabs": [{"param": "win", "options": ["1Y", "3Y", "5Y", "10Y"], "current": win}],
            "blocks": blocks, "source": "Official releases. Monthly data lags by a few weeks."}


# ------------------------------------------------------------------ FED: market-implied policy rate path from fed funds futures
MONTH_CODES = "FGHJKMNQUVXZ"


@fn("fed", "What the market is pricing for the Fed, month by month", "FED", ticker=False, group="Macro")
def fed(t="", a="", **kw):
    today = dt.date.today()
    months = []
    y, m = today.year, today.month
    for _ in range(14):
        months.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    syms = {f"ZQ{MONTH_CODES[m_ - 1]}{str(y_)[2:]}.CBT": (y_, m_) for y_, m_ in months}

    def load():
        from concurrent.futures import ThreadPoolExecutor

        def one(sym):
            try:
                h = yft(sym).history(period="10d", interval="1d", auto_adjust=False)
                c = h["Close"].dropna()
                return sym, (float(c.iloc[-1]), float(c.iloc[-2]) if len(c) > 1 else None, float(c.iloc[0]))
            except Exception:
                return sym, None
        with ThreadPoolExecutor(7) as ex:
            return dict(ex.map(one, list(syms)))
    ahead(("effr",), effr)
    px = cached(("fedfut2",), 900, load)
    try:
        e = effr()
        cur = float(e[-1][1]) if e else None
    except Exception:
        cur = None
    rows = []
    for sym, (y_, m_) in syms.items():
        v = px.get(sym)
        if not v:
            continue
        rate = 100 - v[0]
        rows.append({"month": f"{dt.date(y_, m_, 1):%b %Y}", "rate": rate, "d1": (v[1] - v[0]) * 100 if v[1] else None, "w1": (v[2] - v[0]) * 100,
                     "chg": (rate - cur) * 100 if cur is not None else None, "moves": (rate - cur) / 0.25 if cur is not None else None, "sym": sym})
    if not rows:
        raise ValueError("Fed funds futures prices are not available right now. Try again in a minute.")
    if cur is None:
        cur = rows[0]["rate"]
        for r in rows:
            r["chg"], r["moves"] = (r["rate"] - cur) * 100, (r["rate"] - cur) / 0.25
    last = rows[-1]
    low = min(rows, key=lambda r: r["rate"])
    k = [kpi("Fed funds now", cur, "pct2"), kpi(f"Priced by {rows[min(5, len(rows) - 1)]['month']}", rows[min(5, len(rows) - 1)]["rate"], "pct2"),
         kpi(f"Priced by {last['month']}", last["rate"], "pct2"), kpi("Total change priced", last["chg"], "snum0"),
         kpi("Quarter-point moves priced", last["moves"], "snum1"), kpi("Lowest point", low["rate"], "pct2")]
    c = chart([{"type": "scatter", "mode": "lines+markers", "x": [r["month"] for r in rows], "y": [round(r["rate"], 3) for r in rows], "name": "Implied rate", "line": {"color": AMBER, "width": 2, "shape": "hv"}},
               {"type": "scatter", "mode": "lines", "x": [r["month"] for r in rows], "y": [cur] * len(rows), "name": "Today", "line": {"color": GREY, "width": 1, "dash": "dot"}}],
              {"showlegend": True, "legend": {"orientation": "h", "y": 1.15}, "yaxis": {"ticksuffix": "%"}}, 320, "Average fed funds rate the market expects in each month")
    cols = [("month", "Month", "text"), ("rate", "Implied rate %", "num3"), ("chg", "vs today (bp)", "snum0"), ("moves", "Quarter-point moves", "snum1"), ("d1", "1 day (bp)", "snum1"), ("w1", "Since ~2 weeks ago (bp)", "snum1")]
    direction = "cuts" if last["chg"] < 0 else "hikes"
    notes = [f"Futures are pricing about {abs(last['moves']):.1f} quarter-point {direction} by {last['month']}. Negative numbers mean cuts. bp = hundredths of a percent."]
    links = {"type": "links", "items": [{"title": "Live Fed odds from prediction markets", "url": "#", "meta": "Type ODDS, or use Prediction odds in the menu"},
                                        {"title": "Fed decision odds on Kalshi", "url": "https://kalshi.com/markets/kxfed", "meta": "Prediction market, opens kalshi.com"},
                                        {"title": "CME FedWatch", "url": "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html", "meta": "Meeting-by-meeting probabilities, opens cmegroup.com"},
                                        {"title": "FOMC calendar", "url": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", "meta": "Meeting dates, opens federalreserve.gov"}]}
    return {"title": "FED", "sub": "market-implied rate path", "kpis": k, "kpis_after": True, "notes": notes, "next": ["ODDS", "ECO", "US YCRV", "COT ZT"],
            "blocks": [c, table(rows, cols), links],
            "source": "Our calculation: 100 minus the 30-day fed funds futures price (CME, via yfinance) for each contract month, compared with the latest effective fed funds rate (NY Fed). A monthly average, not a per-meeting probability."}


# ------------------------------------------------------------------ ODDS: prediction-market odds (Polymarket's own embed widgets)
ODDS_TOPICS = {"Fed": [("fed decision", ("fed", "fomc")), ("fed rate cuts", ("fed", "rate"))],
               "Economy": [("recession", ("recession",)), ("inflation", ("inflation", "cpi")), ("unemployment", ("unemployment", "jobs", "payroll"))],
               "Markets": [("S&P 500", ("s&p", "spx", "sp500")), ("nasdaq", ("nasdaq", "ndx")), ("bitcoin price", ("bitcoin", "btc")), ("gold price", ("gold",))]}
ODDS_KALSHI = {"Fed": ("https://kalshi.com/markets/kxfed", "Fed markets on Kalshi"), "Economy": ("https://kalshi.com/category/economics", "Economics markets on Kalshi"),
               "Markets": ("https://kalshi.com/category/financials", "Financial markets on Kalshi")}


def poly_events(query, must):
    def load():
        r = requests.get("https://gamma-api.polymarket.com/public-search", params={"q": query, "limit_per_type": 10}, headers=UA, timeout=25)
        r.raise_for_status()
        out = []
        for e in r.json().get("events") or []:
            title = str(e.get("title") or "")
            if e.get("closed") or e.get("active") is False or not any(w in title.lower() for w in must):
                continue
            ms = []
            for m in e.get("markets") or []:
                if m.get("closed") or m.get("active") is False or not m.get("slug"):
                    continue
                try:
                    yes = float(json.loads(m.get("outcomePrices") or "[]")[0])
                except Exception:
                    yes = None
                ms.append({"slug": m["slug"], "label": m.get("groupItemTitle") or m.get("question") or "", "yes": yes})
            if ms:
                out.append({"slug": e.get("slug"), "title": title, "vol": num(e.get("volume")) or 0, "end": str(e.get("endDate") or "")[:10], "markets": ms})
        return out
    return cached(("poly", query), 900, load)


@fn("odds", "Prediction-market odds: Fed, economy, markets", "ODDS · ODDS FED · ODDS ECONOMY · ODDS MARKETS", ticker=False, group="Macro")
def odds(t="", a="", topic="", **kw):
    ar = args(a) or args(topic)
    topic = next((k_ for k_ in ODDS_TOPICS if ar and k_.upper() == ar[0]), "Fed")
    events, seen, failed = [], set(), 0
    for q, must in ODDS_TOPICS[topic][1:]:
        ahead(("poly", q), lambda q=q, must=must: poly_events(q, must))
    for q, must in ODDS_TOPICS[topic]:
        try:
            for e in poly_events(q, must):
                if e["slug"] not in seen:
                    seen.add(e["slug"])
                    events.append(e)
        except Exception:
            failed += 1
    today = dt.date.today().isoformat()
    settled = lambda e: max((m["yes"] or 0) for m in e["markets"]) >= 0.98  # already decided in all but name, not worth a card
    events = sorted([e for e in events if (not e["end"] or e["end"] >= today) and not settled(e)], key=lambda e: e["vol"], reverse=True)[:7]
    ku, kt = ODDS_KALSHI[topic]
    links = [{"title": kt, "url": ku, "meta": "Opens kalshi.com"}]

    def card(m, title):  # Polymarket's own widget twice: small, and the full one with its chart
        base = f"https://embed.polymarket.com/market.html?market={m['slug']}&theme=dark"
        return {"src": base + "&fit=true&chart=false&buttons=false&volume=false", "big": base, "title": title}

    def when(e):
        d_ = dt.date.fromisoformat(e["end"]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", e["end"] or "") else None
        return f"settles {d_:%b} {d_.day}" + (f", {d_.year}" if d_.year != dt.date.today().year else "") if d_ else ""
    many, single = [], []
    for e in events:
        ms = sorted(e["markets"], key=lambda m: (m["yes"] is None, -(m["yes"] or 0)))
        if len(ms) > 2:
            many.append({"type": "embed", "title": e["title"], "sub": when(e), "items": [card(m, odds_words(m["label"]) or e["title"]) for m in ms[:3]]})
        else:
            single.append(card(ms[0], (e["title"] if len(ms) == 1 or not ms[0]["label"] else ms[0]["label"]) + (f" ({when(e)})" if when(e) else "")))
        links.append({"title": e["title"] + " on Polymarket", "url": f"https://polymarket.com/event/{e['slug']}", "meta": "All outcomes, opens polymarket.com"})
    blocks = many + ([{"type": "embed", "title": "Yes or no", "sub": "", "items": single}] if single else [])
    if not blocks:
        blocks.append({"type": "text", "text": "Live odds did not load right now. Use the links below." if failed else "No open markets found for this topic right now."})
    blocks.append({"type": "links", "items": links})
    return {"title": "ODDS " + topic.upper(), "sub": "what people betting real money expect", "tabs": [{"param": "topic", "options": list(ODDS_TOPICS), "current": topic}],
            "next": ["FED", "ECO", "COT"], "blocks": blocks,
            "source": "Each card is a live Polymarket widget (embed.polymarket.com): the percentage is what the bets imply. The most likely outcomes come first. "
                      "Prediction markets can be thin and wrong. Not available to trade in every country. Not financial advice."}


def odds_words(label):
    """Rate steps in plain words: "25 bps increase" becomes "Up 0.25 points"."""
    m = re.fullmatch(r"\s*(\d+)(\+?)\s*bps?\s+(increase|decrease|hike|cut)\s*", str(label or ""), re.I)
    if not m:
        return str(label or "").strip()
    up = m.group(3).lower() in ("increase", "hike")
    return f"{'Up' if up else 'Down'} {int(m.group(1)) / 100:.2f} points" + (" or more" if m.group(2) else "")


# ------------------------------------------------------------------ COT: CFTC Commitments of Traders (futures positioning)
COT_MKTS = {"NQ": ("209742", "Nasdaq 100 E-mini"), "ES": ("13874A", "S&P 500 E-mini"), "YM": ("124603", "Dow E-mini"), "RTY": ("239742", "Russell 2000 E-mini"),
            "VX": ("1170E1", "VIX futures"), "ZT": ("042601", "2-year Treasury note"), "ZN": ("043602", "10-year Treasury note"), "ZB": ("020601", "30-year Treasury bond"),
            "GC": ("088691", "Gold"), "SI": ("084691", "Silver"), "HG": ("085692", "Copper"), "CL": ("067651", "WTI crude oil"), "NG": ("023651", "Natural gas"),
            "BTC": ("133741", "Bitcoin (CME)"), "EUR": ("099741", "Euro FX"), "JPY": ("097741", "Japanese yen"), "DX": ("098662", "US dollar index")}
COT_ALIAS = {"NQ=F": "NQ", "ES=F": "ES", "YM=F": "YM", "RTY=F": "RTY", "GC=F": "GC", "SI=F": "SI", "HG=F": "HG", "CL=F": "CL", "NG=F": "NG", "BTC-USD": "BTC", "6E": "EUR", "6J": "JPY",
             "NASDAQ": "NQ", "SPX": "ES", "GOLD": "GC", "OIL": "CL", "CRUDE": "CL", "BITCOIN": "BTC", "VIX": "VX", "10Y": "ZN", "2Y": "ZT", "30Y": "ZB", "DXY": "DX"}
COT_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"


def cot_rows(codes, years=3):
    since = (dt.date.today() - dt.timedelta(days=365 * years + 14)).isoformat()

    def load():
        inlist = ",".join("'" + c + "'" for c in codes)
        r = requests.get(COT_URL, params={"$where": f"cftc_contract_market_code in ({inlist}) AND report_date_as_yyyy_mm_dd > '{since}'",
                                          "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": 20000}, headers=UA, timeout=40)
        r.raise_for_status()
        out = []
        for x in r.json():
            g = lambda k_: num(x.get(k_)) or 0.0
            out.append({"code": x.get("cftc_contract_market_code"), "date": str(x.get("report_date_as_yyyy_mm_dd", ""))[:10], "name": x.get("market_and_exchange_names", ""),
                        "oi": g("open_interest_all"), "sl": g("noncomm_positions_long_all"), "ss": g("noncomm_positions_short_all"),
                        "cl": g("comm_positions_long_all"), "cs": g("comm_positions_short_all"), "rl": g("nonrept_positions_long_all"), "rs": g("nonrept_positions_short_all")})
        if not out:
            raise RuntimeError("The CFTC sent an empty list. Try again in a few minutes.")
        return out
    return cached(("cot", tuple(sorted(codes)), years), 6 * 3600, load, disk=True)


@fn("cot", "Futures positioning: who is long and short (CFTC weekly report)", "COT · COT NQ · COT GC · COT CL", ticker=False, group="Macro")
def cot(t="", a="", **kw):
    ar = args(a) or ([t.upper()] if t and t.upper() not in ("US",) else [])
    key = COT_ALIAS.get(ar[0], ar[0]) if ar else ""
    if key and key not in COT_MKTS:
        raise ValueError("Markets: " + " ".join(COT_MKTS) + ".   Example: COT NQ")
    if not key:
        data = cot_rows([c for c, _ in COT_MKTS.values()])
        rows = []
        for k_, (code, nice) in COT_MKTS.items():
            ser = [x for x in data if x["code"] == code]
            if not ser:
                continue
            nets = [x["sl"] - x["ss"] for x in ser]
            cur, prev = nets[0], (nets[1] if len(nets) > 1 else None)
            lo, hi = min(nets), max(nets)
            rows.append({"mkt": f"{nice}|COT {k_}", "net": cur, "chg": cur - prev if prev is not None else None, "pctoi": cur / ser[0]["oi"] * 100 if ser[0]["oi"] else None,
                         "rank": (cur - lo) / (hi - lo) * 100 if hi > lo else None, "comm": ser[0]["cl"] - ser[0]["cs"], "oi": ser[0]["oi"], "date": ser[0]["date"], "_cmd": f"COT {k_}"})
        if not rows:
            raise ValueError("The CFTC report did not load. Try again in a minute.")
        cols = [("mkt", "Market", "cmdbtn"), ("net", "Speculators net", "snum0"), ("chg", "Week change", "snum0"), ("pctoi", "Net % of open interest", "spct1"),
                ("rank", "3-year range %", "num0"), ("comm", "Commercials net", "snum0"), ("oi", "Open interest", "num0"), ("date", "Report date", "date")]
        return {"title": "COT", "sub": "futures positioning", "notes": ["Speculators net = large speculators' longs minus shorts, in contracts. 3-year range: 100 means the most bullish they have been in 3 years, 0 the most bearish. Extremes often mark crowded trades. Click a market for its history."],
                "blocks": [table(rows, cols)], "source": "CFTC Commitments of Traders, legacy futures-only report. Positions as of each Tuesday, published Friday."}
    code, nice = COT_MKTS[key]
    ser = [x for x in cot_rows([c for c, _ in COT_MKTS.values()]) if x["code"] == code]
    if not ser:
        raise ValueError(f"No CFTC data came back for {nice}.")
    ser = sorted(ser, key=lambda x: x["date"])
    spec = [x["sl"] - x["ss"] for x in ser]
    comm = [x["cl"] - x["cs"] for x in ser]
    small = [x["rl"] - x["rs"] for x in ser]
    x_ = [x["date"] for x in ser]
    lo, hi = min(spec), max(spec)
    last = ser[-1]
    k = [kpi("Speculators net", spec[-1], "snum0"), kpi("Week change", spec[-1] - spec[-2] if len(spec) > 1 else None, "snum0"), kpi("3-year range %", (spec[-1] - lo) / (hi - lo) * 100 if hi > lo else None, "num0"),
         kpi("Spec longs", last["sl"], "num0"), kpi("Spec shorts", last["ss"], "num0"), kpi("Commercials net", comm[-1], "snum0"), kpi("Open interest", last["oi"], "num0")]
    c = chart([{"type": "scatter", "x": x_, "y": spec, "name": "Large speculators", "line": {"color": AMBER, "width": 2}},
               {"type": "scatter", "x": x_, "y": comm, "name": "Commercials (hedgers)", "line": {"color": WHITE, "width": 1}},
               {"type": "scatter", "x": x_, "y": small, "name": "Small traders", "line": {"color": GREY, "width": 1, "dash": "dot"}}],
              {"showlegend": True, "legend": {"orientation": "h", "y": 1.15}}, 340, f"{nice}: net position in contracts (longs minus shorts)")
    rows = [{"date": x["date"], "sl": x["sl"], "ss": x["ss"], "net": x["sl"] - x["ss"], "comm": x["cl"] - x["cs"], "oi": x["oi"]} for x in reversed(ser[-16:])]
    cols = [("date", "Report date", "date"), ("sl", "Spec longs", "num0"), ("ss", "Spec shorts", "num0"), ("net", "Spec net", "snum0"), ("comm", "Commercials net", "snum0"), ("oi", "Open interest", "num0")]
    return {"title": f"COT {key}", "sub": nice, "kpis": k, "kpis_after": True, "tabs": [{"param": "a", "options": list(COT_MKTS), "current": key}],
            "notes": [str(last["name"])], "next": ["COT"], "blocks": [c, table(rows, cols, title="Last 16 weeks")],
            "source": "CFTC Commitments of Traders, legacy futures-only report. Positions as of each Tuesday, published Friday."}


# ------------------------------------------------------------------ AUC: Treasury auctions (results and upcoming)
FISCAL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"


def _pick(d, *names):
    for n_ in names:
        v = d.get(n_)
        if v not in (None, "", "null"):
            return v
    return None


@fn("auc", "Treasury auctions: results, demand and what is coming up", "AUC · AUC BILL · AUC NOTE · AUC BOND · AUC TIPS", ticker=False, group="Macro")
def auc(t="", a="", kind="", **kw):
    ar = args(a) or args(kind)
    kind = ar[0].title() if ar and ar[0] in ("BILL", "NOTE", "BOND", "TIPS", "FRN") else "All"
    kind = {"Tips": "TIPS", "Frn": "FRN"}.get(kind, kind)

    def load_td():
        base = "https://www.treasurydirect.gov/TA_WS/securities/"
        r = requests.get(base + "auctioned", params={"format": "json", "days": 200}, headers=UA, timeout=40)
        r.raise_for_status()
        res = []
        for x in r.json():
            res.append({"security_type": x.get("securityType"), "security_term": x.get("securityTerm"), "original_security_term": x.get("originalSecurityTerm"), "auction_date": str(_pick(x, "competitiveAuctionCloseDate", "auctionDate") or "")[:10],
                        "issue_date": str(x.get("issueDate") or "")[:10], "high_yield": x.get("highYield"), "high_investment_rate": _pick(x, "investmentRate", "highInvestmentRate"), "high_discnt_rate": _pick(x, "highRate", "highDiscountRate"),
                        "high_discnt_margin": x.get("highDiscountMargin"), "bid_to_cover_ratio": x.get("bidToCoverRatio"), "offering_amt": x.get("offeringAmount"),
                        "total_accepted": _pick(x, "grandTotalParAwarded", "totalAccepted"), "indirect_bidder_accepted": _pick(x, "indirectBiddersCompetitiveParAwarded"),
                        "direct_bidder_accepted": _pick(x, "directBiddersCompetitiveParAwarded"), "primary_dealer_accepted": _pick(x, "primaryDealersCompetitiveParAwarded", "primaryDealerCompetitiveParAwarded"),
                        "inflation_index_security": x.get("inflationProtected"), "floating_rate": x.get("floatingRate"), "cusip": x.get("cusip")})
        if not res:
            raise ValueError("empty")
        try:
            u = requests.get(base + "upcoming", params={"format": "json"}, headers=UA, timeout=30)
            up = [{"security_type": x.get("securityType"), "security_term": x.get("securityTerm"), "auction_date": str(_pick(x, "competitiveAuctionCloseDate", "auctionDate") or "")[:10],
                   "issue_date": str(x.get("issueDate") or "")[:10], "offering_amt": x.get("offeringAmount"), "cusip": x.get("cusip")} for x in (u.json() if u.ok else [])]
        except Exception:
            up = []
        return sorted(res, key=lambda r_: r_["auction_date"], reverse=True), up, "TreasuryDirect"

    def load():
        try:
            return load_td()
        except Exception:
            pass
        since = (dt.date.today() - dt.timedelta(days=200)).isoformat()
        r = requests.get(FISCAL.rstrip("/") + "/v1/accounting/od/auctions_query", params={"filter": f"auction_date:gte:{since}", "sort": "-auction_date", "page[size]": 400}, headers=UA, timeout=40)
        r.raise_for_status()
        res = r.json().get("data", [])
        try:
            u = requests.get(FISCAL.rstrip("/") + "/v1/accounting/od/upcoming_auctions", params={"sort": "auction_date", "page[size]": 100}, headers=UA, timeout=30)
            up = u.json().get("data", []) if u.ok else []
        except Exception:
            up = []
        return res, up, "Fiscal Data"
    res, up, src_name = cached(("auc3",), 1800, load, disk=True)
    today = dt.date.today().isoformat()
    done, rows, pend = [], [], []
    for x in res:
        typ = str(_pick(x, "security_type") or "")
        tips = str(_pick(x, "inflation_index_security", "tips") or "").lower() in ("yes", "y", "true")
        frn = str(_pick(x, "floating_rate", "frn") or "").lower() in ("yes", "y", "true")
        label = "TIPS" if tips else "FRN" if frn else typ
        rate = num(_pick(x, "high_yield", "high_investment_rate", "high_discnt_rate", "high_discnt_margin"))
        btc = num(_pick(x, "bid_to_cover_ratio"))
        if rate is None and btc is None:
            d_ = str(x.get("auction_date", ""))[:10]
            if d_ >= today and not up:
                pend.append({"date": d_, "type": label, "term": _pick(x, "security_term"), "size": (num(_pick(x, "offering_amt")) or 0) / 1e9 or None,
                             "issue": str(_pick(x, "issue_date") or "")[:10], "cusip": x.get("cusip")})
            continue
        parts = [num(_pick(x, n_)) for n_ in ("indirect_bidder_accepted", "direct_bidder_accepted", "primary_dealer_accepted")]
        tot = sum(p_ for p_ in parts if p_) if all(p_ is not None for p_ in parts) else (num(_pick(x, "total_accepted")) or 0)
        share = lambda *n_: (num(_pick(x, *n_)) / tot * 100) if tot and num(_pick(x, *n_)) is not None else None
        done.append({"date": str(x.get("auction_date", ""))[:10], "type": label, "term": _pick(x, "security_term", "original_security_term"), "first": _pick(x, "original_security_term", "security_term"), "rate": rate, "btc": btc,
                     "size": (num(_pick(x, "offering_amt")) or 0) / 1e9 or None, "ind": share("indirect_bidder_accepted"), "dir": share("direct_bidder_accepted"),
                     "pd": share("primary_dealer_accepted"), "cusip": x.get("cusip")})
    rows = [r for r in done if kind == "All" or r["type"].upper() == kind.upper()]
    coupons = [r for r in done if r["type"] in ("Note", "Bond")][:40]
    nxt = []
    for x in up:
        d_ = str(x.get("auction_date", ""))[:10]
        if d_ >= today:
            nxt.append({"date": d_, "type": _pick(x, "security_type"), "term": _pick(x, "security_term"), "size": (num(_pick(x, "offering_amt")) or 0) / 1e9 or None,
                        "issue": str(_pick(x, "issue_date") or "")[:10], "cusip": x.get("cusip")})
    nxt = sorted(nxt or pend, key=lambda r: r["date"])
    k = []
    for term in ("2-Year", "10-Year", "30-Year"):
        hit = next((r for r in done if str(r["first"]).startswith(term) and r["type"] in ("Note", "Bond")), None)
        if hit:
            on = dt.date.fromisoformat(hit["date"])
            k += [kpi(f"{term} high yield, {on:%b} {on.day}", hit["rate"], "pct3"), kpi(f"{term} bid-to-cover", hit["btc"], "num2")]
    blocks = []
    if nxt:
        blocks.append(table(nxt[:20], [("date", "Auction date", "date"), ("type", "Type", "text"), ("term", "Term", "text"), ("size", "Size $B", "num1"), ("issue", "Settles", "date"), ("cusip", "CUSIP", "text")], title="Coming up"))
    if coupons:
        cc = sorted(coupons, key=lambda r: r["date"])
        blocks.append(chart([{"type": "bar", "x": [f"{r['date']} {r['term']}" for r in cc], "y": [r["btc"] for r in cc], "name": "Bid-to-cover", "marker": {"color": AMBER}}],
                            {"xaxis": {"showticklabels": False}}, 240, "Demand at recent note and bond auctions (bid-to-cover, higher means more demand)"))
    blocks.append(table(rows[:60], [("date", "Auction date", "date"), ("type", "Type", "text"), ("term", "Term", "text"), ("rate", "High rate %", "num3"), ("btc", "Bid-to-cover", "num2"),
                                    ("size", "Size $B", "num1"), ("ind", "Indirect %", "num1"), ("dir", "Direct %", "num1"), ("pd", "Dealers %", "num1")], title="Results"))
    return {"title": "AUC" + ("" if kind == "All" else " " + kind.upper()), "sub": "Treasury auctions", "kpis": k, "tabs": [{"param": "kind", "options": ["All", "Bill", "Note", "Bond", "TIPS", "FRN"], "current": kind}],
            "notes": ["Bid-to-cover = dollars bid for every dollar sold. Indirect bidders are mostly foreign buyers and funds. A high dealer share means weak outside demand."], "next": ["US YCRV", "FED"],
            "blocks": blocks, "source": f"U.S. Treasury ({src_name}) auction results. Public data. Bidder shares are of competitive awards."}


# ------------------------------------------------------------------ PORT: portfolio


def port_read():
    f = port_file()
    raw = f.read_text(encoding="utf-8-sig") if f.exists() else ""
    sample = bool(raw.strip()) and "SAMPLE" in raw.splitlines()[0].upper()
    try:
        pf = pd.read_csv(io.StringIO(raw), comment="#")
        pf.columns = [c.strip().lower() for c in pf.columns]
        pf["ticker"] = pf["ticker"].astype(str).str.upper().str.strip()
        pf["shares"] = pd.to_numeric(pf["shares"], errors="coerce")
        if "cost" in pf.columns:
            pf["cost"] = pd.to_numeric(pf["cost"], errors="coerce")
        if "bought" in pf.columns:
            pf["bought"] = pf["bought"].astype(str).str.strip().where(pf["bought"].astype(str).str.match(r"^\d{4}-\d{2}-\d{2}$"), None)
        pf = pf[pf["shares"] > 0].reset_index(drop=True)
    except Exception:
        pf = pd.DataFrame(columns=["ticker", "shares", "cost"])
    return pf, sample


def port_write(pf):
    cols = [c for c in ("ticker", "shares", "cost", "bought") if c in pf.columns]
    f_ = port_file()
    tmp = f_.with_name(f"{f_.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(pf[cols].to_csv(index=False), encoding="utf-8")
    os.replace(tmp, f_)


FN_ALIAS = {'weekly': 'week', 'weeklies': 'week', 'weeklymoves': 'week', 'expectedmove': 'week', 'expectedmoves': 'week', 'news': 'n', 'headlines': 'n', 'ecal': 'cal', 'calendar': 'cal', 'earnings': 'cal', 'portfolio': 'port', 'watchlist': 'wl', 'chart': 'gp', 'price': 'gp', 'financials': 'fa', 'valuation': 'dcf', 'insiders': 'ins', 'options': 'omon', 'holders': 'own', 'owners': 'own', 'dividend': 'div', 'dividends': 'div', 'screener': 'screen', 'ipos': 'ipo', 'debt': 'tsy', 'oil': 'energy', 'currencies': 'fx', 'yields': 'ycrv', 'curve': 'ycrv', 'fractal': 'reach', 'fractals': 'reach', 'howfar': 'reach', 'targets': 'reach', 'gap': 'habits', 'gaps': 'habits', 'gapfill': 'habits', 'firsthour': 'habits', 'openingrange': 'habits', 'orb': 'habits', 'dayhabits': 'habits', 'daystats': 'habits', 'contract': 'option', 'call': 'option', 'put': 'option'}  # plain words people type, mapped to the page code


PORT_VIEWS = ["Holdings", "Report card"]


def split_history(t):
    """[(YYYY-MM-DD, ratio)] stock splits for a ticker, from Yahoo; cached six hours."""
    def load():
        sp = yft(t).splits
        return [(d.strftime("%Y-%m-%d"), float(r)) for d, r in sp.items() if r and float(r) > 0 and float(r) != 1.0]
    try:
        return cached(("splits", t), 6 * 3600, load, disk=True, swr=7 * 86400)
    except Exception:
        return []


def port_splits(pf):
    """Prices are split-adjusted, typed-in shares and cost are not. With a buy date, apply later splits;
    without one, flag splits in the last two years so the user can check."""
    pf = pf.copy()
    notes, adj = [], []
    cut = (dt.date.today() - dt.timedelta(days=730)).isoformat()
    for i, r in pf.iterrows():
        sp = split_history(r["ticker"])
        b = r.get("bought") if "bought" in pf.columns else None
        if b and isinstance(b, str):
            f = 1.0
            for d, ratio in sp:
                if d > b:
                    f *= ratio
            if f != 1.0:
                pf.at[i, "shares"] = r["shares"] * f
                if "cost" in pf.columns and pd.notna(r.get("cost")):
                    pf.at[i, "cost"] = r["cost"] / f
                adj.append(f"{r['ticker']} (x{f:g})")
        else:
            recent = [(d, ratio) for d, ratio in sp if d >= cut]
            if recent:
                d, ratio = recent[-1]
                kind = f"{ratio:g}-for-1 split" if ratio >= 1 else f"1-for-{1 / ratio:g} reverse split"
                c_ = r.get("cost") if "cost" in pf.columns else None
                c_txt = "" if c_ is None or pd.isna(c_) else f"{c_:g} "
                notes.append(f"{r['ticker']} had a {kind} on {d}. Prices here are in after-split terms. If the shares or cost you typed are from before the split, "
                             f"re-add it with the date you bought (PORT ADD {r['ticker']} {r['shares']:g} {c_txt}YYYY-MM-DD) and it will convert them.")
    if adj:
        notes.insert(0, "Adjusted for splits since you bought: " + ", ".join(adj) + ". Shares and cost below are in today's terms.")
    return pf, notes


def port_spread(pf, names, rets):
    """How spread out the money is, as (rows for the table, the same as checks)."""
    wts = pf.set_index("ticker")["weight"].sort_values(ascending=False)
    top1, top3 = float(wts.iloc[0]), float(wts.iloc[:3].sum())
    checks = []
    checks.append(["Biggest position", f"{wts.index[0]} {top1:.0f}%", "Good" if top1 <= 25 else "Watch",
                   "Over 25% in one stock means one bad report can sink the whole portfolio." if top1 > 25 else "No single stock dominates."])
    if len(names) <= 3:
        checks.append(["Number of holdings", f"{len(names)} position{'s' if len(names) != 1 else ''}", "Watch",
                       "With 3 or fewer holdings, each one swings the whole result. A broad fund like SPY counts as many stocks."])
    else:
        checks.append(["Top 3 positions", f"{top3:.0f}% of the money", "Good" if top3 <= 60 else "Watch",
                       "Most of your result depends on these three." if top3 > 60 else "Spread is reasonable."])
    if rets is not None and rets.shape[1] >= 2:
        names = list(rets.columns)
        cm = rets[names].tail(252).corr().values
        avgc = float((cm.sum() - len(names)) / (len(names) ** 2 - len(names)))
        checks.append(["How much your stocks move together", f"{avgc:.2f} average correlation", "Good" if avgc < 0.6 else "Watch",
                       "High means they tend to rise and fall together, so owning more of them adds less protection." if avgc >= 0.6 else "They do not all move in lockstep, which spreads risk."])
    return [{"c": c_[0], "r": c_[1], "s": {"Good": "OK", "Watch": "Look"}[c_[2]], "m": c_[3]} for c_ in checks], checks


CUR_EXCH = {"L": "GBp", "TO": "CAD", "V": "CAD", "NE": "CAD", "DE": "EUR", "F": "EUR", "PA": "EUR", "AS": "EUR", "MI": "EUR", "MC": "EUR", "BR": "EUR", "HE": "EUR", "LS": "EUR", "VI": "EUR", "IR": "EUR",
            "T": "JPY", "HK": "HKD", "KS": "KRW", "KQ": "KRW", "SW": "CHF", "AX": "AUD", "ST": "SEK", "CO": "DKK", "OL": "NOK", "NS": "INR", "BO": "INR", "TW": "TWD", "TWO": "TWD", "SS": "CNY",
            "SZ": "CNY", "SA": "BRL", "MX": "MXN", "TA": "ILA", "JO": "ZAc", "SI": "SGD", "JK": "IDR"}  # for when Yahoo's summary does not answer


def port_cur(t):
    """The currency a holding is priced in. Only tickers of other countries (with a dot) and coins against other money can be anything but dollars."""
    if "." not in t:
        return t.rsplit("-", 1)[1] if re.search(r"-(EUR|GBP|CAD|AUD|JPY)$", t) else "USD"
    try:
        c = info(t).get("currency")
    except Exception:
        c = None
    return c or CUR_EXCH.get(t.rsplit(".", 1)[1], "USD")


def port_dollars(names):
    """({ticker: dollars for one unit of its price}, one line about the rates used, tickers whose rate did not load)"""
    per, used, lost = {}, {}, []
    for n_, c in zip(names, pmap(port_cur, names, n=6)):
        c = c or "USD"
        iso = cur_iso(c)
        if iso == "USD":
            per[n_] = 1.0 / cur_per(c)
            continue
        try:
            used[iso] = fx_rate(iso, "USD")
            per[n_] = used[iso] / cur_per(c)
        except Exception:
            lost.append(n_)
    line = "Converted to dollars: " + ", ".join(f"1 {k_} = ${v:.4g}" for k_, v in sorted(used.items())) + ". Price and cost stay in the money each stock trades in" + \
           (", in London that is pence" if "GBP" in used else "") + ". Moves of the currency itself are not in the yearly figures." if used else ""
    return per, line, lost


def port_card(pf, names, pr, spy, total, rets=None):
    """Plain-words report card for the portfolio, at today's weights over the last two years. pr is empty when no holding has a year of prices."""
    if not len(pr):
        rows, _ = port_spread(pf, names, None)
        return [], "None of your holdings has a full year of prices yet, so there is nothing to compare with the market.", [table(rows, FLAG_COLS, "Report card")]
    curve, bench = (1 + pr).cumprod(), (1 + spy).cumprod()
    n = len(pr)
    ann = curve.iloc[-1] ** (252 / n) - 1
    sann = bench.iloc[-1] ** (252 / len(spy)) - 1 if len(spy) > 30 else None
    vol = pr.std() * math.sqrt(252)
    try:
        rf = float(closes(["^IRX"], "1mo")["^IRX"].dropna().iloc[-1]) / 100
    except Exception:
        rf = 0.04
    sharpe = (ann - rf) / vol if vol else None
    ssharpe = (sann - rf) / (spy.std() * math.sqrt(252)) if sann is not None and spy.std() else None
    y1 = float((1 + pr).tail(252).prod() - 1) * 100
    sy1 = float((1 + spy).tail(252).prod() - 1) * 100 if len(bench) > 30 else None
    mo = (1 + pr).resample("ME").prod() - 1
    smo = (1 + spy).resample("ME").prod() - 1
    dd_now = float(curve.iloc[-1] / curve.cummax().iloc[-1] - 1) * 100
    mdd = float((curve / curve.cummax() - 1).min()) * 100
    smdd = float((bench / bench.cummax() - 1).min()) * 100 if len(bench) > 30 else None
    checks = []
    if sy1 is not None:
        diff = y1 - sy1
        checks.append(["Return vs the market (1 year)", f"{y1:+.1f}% vs SPY {sy1:+.1f}%", "Good" if diff >= 0 else "Watch",
                       f"You {'beat' if diff >= 0 else 'trailed'} the S&P 500 by {abs(diff):.1f} points. Buying SPY is the free alternative to beat."])
    if sharpe is not None:
        checks.append(["Return for the risk taken (Sharpe)", f"{sharpe:.2f}" + (f" vs SPY {ssharpe:.2f}" if ssharpe is not None else ""),
                       "Good" if ssharpe is None or sharpe >= ssharpe else "Watch",
                       "How much return you got for each unit of ups and downs, after the T-bill rate. Above 1 is strong, under 0.5 is weak."])
    checks.append([f"Worst drop ({'2 years' if (pr.index[-1] - pr.index[0]).days > 690 else f'since {pr.index[0]:%b %Y}'})", f"{mdd:.1f}%" + (f" vs SPY {smdd:.1f}%" if smdd is not None else ""),
                   "Good" if smdd is None or mdd >= smdd - 5 else "Watch", "The biggest fall from a high. Ask yourself if you could sit through it again without selling."])
    _, more = port_spread(pf, names, rets)
    checks += more
    rows = [{"c": c_[0], "r": c_[1], "s": c_[2], "m": c_[3]} for c_ in checks]
    for r in rows:
        r["s"] = {"Good": "OK", "Watch": "Look"}[r["s"]]
    mrows = []
    for d_ in mo.index[-12:][::-1]:
        sv = float(smo.get(d_)) * 100 if d_ in smo.index else None
        mrows.append({"m": f"{d_:%b %Y}", "p": float(mo[d_]) * 100, "s": sv, "d": float(mo[d_]) * 100 - sv if sv is not None else None})
    good = sum(1 for c_ in checks if c_[2] == "Good")
    summary = (f"{good} of {len(checks)} checks look healthy. " + ("You are beating the market with similar or less risk." if checks and checks[0][2] == "Good" and (sharpe or 0) >= (ssharpe or 0)
               else "Compare yourself with simply owning SPY: if you trail it for years, the extra work is not paying."))
    best, worst = mo.idxmax(), mo.idxmin()
    cost = (pf["cost"] * pf["shares"] * pf["usd"]).sum() if "cost" in pf.columns and pf["cost"].notna().all() else None
    mine = (total / cost - 1) * 100 if cost else None
    k = [kpi("Your return since buying, without dividends", mine, "spct1"), kpi("This mix, last 12 months", y1, "spct1"), kpi("SPY, last 12 months", sy1, "spct1"), kpi("Sharpe (this mix)", sharpe),
         kpi("Below last high now", dd_now, "spct1"),
         kpi(f"Best month ({best:%b %y})", float(mo.max()) * 100, "spct1"), kpi(f"Worst month ({worst:%b %y})", float(mo.min()) * 100, "spct1"),
         kpi("Months up", float((mo > 0).mean() * 100), "pct1")]
    return k, summary, [table(rows, [("c", "Check", "text"), ("r", "Result", "text"), ("s", "Flag", "impact"), ("m", "What it means", "text")], "Report card"),
                        table(mrows, [("m", "Month", "text"), ("p", "You", "spct1"), ("s", "SPY", "spct1"), ("d", "Difference", "spct1")], "Last 12 months vs SPY")]


def shrunk_cov(x):
    """Covariance of daily returns, pulled toward an even spread (Ledoit and Wolf 2004), so a short history does not give wild weights."""
    x = np.asarray(x, dtype=float)
    n, p = x.shape
    x = x - x.mean(axis=0)
    emp = x.T @ x / n
    mu = float(np.trace(emp)) / p
    x2 = x ** 2
    delta_ = float(((x.T @ x) ** 2).sum()) / n ** 2
    beta = (float((x2.T @ x2).sum()) / n - delta_) / (p * n)
    delta = (delta_ - 2 * mu * float(np.trace(emp)) + p * mu ** 2) / p
    k_ = 0.0 if delta <= 0 or beta <= 0 else min(beta, delta) / delta
    return (1 - k_) * emp + k_ * mu * np.eye(p)


def port_models(rets):
    """Three textbook mixes from past daily returns, long only, adding up to 100%: lowest swings, best return per unit of swing,
    and equal risk from every position. Small exact solvers, so nobody waits for a big optimiser to load."""
    names, cov, mu = list(rets.columns), shrunk_cov(rets.values), rets.values.mean(axis=0)
    p, dg = len(names), np.diag(cov).copy()
    # lowest swings: move weight from the worst to the best position until nothing can be gained
    w = np.full(p, 1 / p)
    g = cov @ w
    for _ in range(20000):
        i = int(np.argmin(g))
        j = int(np.argmax(np.where(w > 1e-14, g, -np.inf)))
        if g[j] - g[i] < 1e-10 * dg.mean():
            break
        d = min(w[j], (g[j] - g[i]) / max(cov[i, i] + cov[j, j] - 2 * cov[i, j], 1e-18))
        w[i] += d
        w[j] -= d
        g += d * (cov[:, i] - cov[:, j])
    # best return for the swings: same direction as the best mix without a budget, then scaled to 100%
    y = np.zeros(p)
    if mu.max() > 0:
        for _ in range(5000):
            old = y.copy()
            for i in range(p):
                y[i] = max(0.0, (mu[i] - cov[i] @ y + dg[i] * y[i]) / dg[i])
            if np.abs(y - old).max() < 1e-9 * max(y.max(), 1e-12):
                break
    # equal risk from each position
    x = 1 / np.sqrt(dg * p)
    for _ in range(2000):
        old = x.copy()
        for i in range(p):
            c_ = cov[i] @ x - dg[i] * x[i]
            x[i] = (-c_ + math.sqrt(c_ * c_ + 4 * dg[i] / p)) / (2 * dg[i])
        if np.abs(x - old).max() < 1e-10 * x.max():
            break
    pc = lambda v: {n_: round(float(a_) * 100, 4) for n_, a_ in zip(names, v / v.sum())} if v.sum() > 0 else {}
    return {"mv": pc(w), "ms": pc(y), "rp": pc(x)}


@fn("port", "Your portfolio: value, P&L, risk, model weights", "PORT · PORT ADD AAPL 10 250 · PORT DEL AAPL · PORT CLEAR", ticker=False, group="Portfolio")
def port(t="", a="", view="", **kw):
    ar = args(a)
    view = view if view in PORT_VIEWS else PORT_VIEWS[0]
    pf, sample = port_read()
    pform = form("PORT ADD {ticker} {shares} {cost} {bought}", [("ticker", "Ticker", ""), ("shares", "Shares", ""), ("cost", "Cost per share (optional)", ""),
                 ("bought", "Date bought, YYYY-MM-DD (optional, fixes splits)", "")], "Add or update position")
    if ar and ar[0] in ("ADD", "DEL", "CLEAR"):
        with S.LOCK:
            pf, sample = port_read()
            if sample:
                pf = pf.iloc[0:0]
            if ar[0] == "CLEAR":
                pf = pf.iloc[0:0]
            elif ar[0] == "DEL" and len(ar) > 1:
                pf = pf[pf["ticker"] != ar[1]]
            elif ar[0] == "ADD":
                sh = num(ar[2]) if len(ar) > 2 else None
                if len(ar) < 3 or sh is None or sh <= 0 or not all(ch.isalnum() or ch in "-.^=" for ch in ar[1]) or len(ar[1]) > 15:
                    raise ValueError("Usage: PORT ADD AAPL 10 250 2023-05-01   (ticker, shares, cost per share, date bought; the last two are optional)")
                rest = ar[3:]
                bought = next((x_ for x_ in rest if re.match(r"^\d{4}-\d{2}-\d{2}$", x_)), None)
                if bought:
                    try:
                        if dt.date.fromisoformat(bought) > dt.date.today():
                            raise ValueError
                    except ValueError:
                        raise ValueError("Date bought must be a real past date like 2023-05-01.")
                cost_ = next((num(x_) for x_ in rest if x_ != bought and num(x_) is not None), None)
                pf = pf[pf["ticker"] != ar[1]]
                if len(pf) >= 40:
                    raise ValueError("A portfolio can hold up to 40 positions here.")
                pf = pd.concat([pf, pd.DataFrame([{"ticker": ar[1], "shares": sh, "cost": cost_, "bought": bought}])], ignore_index=True)
            port_write(pf)
        pf, sample = port_read()
    if pf.empty:
        return {"title": "PORT", "sub": "my portfolio", "blocks": [pform, {"type": "text", "text": "No positions yet. Add your first one above: ticker, number of shares, and what you paid per share."}], "source": ""}
    names = pf["ticker"].tolist()
    px = closes(names, "2y").ffill()
    bad = [n_ for n_ in names if n_ not in px.columns or px[n_].dropna().size < 2]
    if bad:
        pf = pf[~pf["ticker"].isin(bad)]
        names = pf["ticker"].tolist()
        if not names:
            return {"title": "PORT", "sub": "my portfolio", "notes": ["No price data found for: " + ", ".join(bad) + ". Check the tickers."],
                    "blocks": [pform, {"type": "text", "text": "Remove a wrong ticker with: PORT DEL TICKER"}], "source": ""}
        px = px[names]
    was = set(px.attrs.get("was", ())) & set(names)
    pf, split_notes = port_splits(pf)
    per, fx_line, lost = port_dollars(names)
    if lost:
        pf = pf[~pf["ticker"].isin(lost)].reset_index(drop=True)
        names = [n_ for n_ in names if n_ not in lost]
        if not names:
            raise RuntimeError("The exchange rates did not load. Try again in a minute.")
        px = px[names]
        was &= set(names)
    last, prev = px.iloc[-1], px.iloc[-2]
    pf["usd"] = pf["ticker"].map(per)
    pf["price"] = pf["ticker"].map(last)
    pf["d1"] = pf["ticker"].map((last / prev - 1) * 100)
    if was:
        pf.loc[pf["ticker"].isin(was), "d1"] = np.nan
    pf["value"] = pf["shares"] * pf["price"] * pf["usd"]
    total = float(pf["value"].sum())
    pf["weight"] = pf["value"] / total * 100
    if "cost" in pf.columns:
        pf["pnl"] = (pf["price"] - pf["cost"]) * pf["shares"] * pf["usd"]
        pf["pnl_pct"] = (pf["price"] / pf["cost"] - 1) * 100
    # what this mix did: on the days US stocks trade, and only with holdings that have at least a year of prices
    spy = closes(["SPY"], "2y")["SPY"].dropna()
    hist = px[px.index.isin(spy.index)]
    goal = hist.index[-1] - pd.DateOffset(years=1)
    young = [n_ for n_ in names if (hist[n_].first_valid_index() or hist.index[-1]) > goal + pd.Timedelta(days=7)]
    mix = [n_ for n_ in names if n_ not in young]
    rets = hist[mix].pct_change().dropna() if mix else pd.DataFrame()
    w = pf.set_index("ticker")["value"].reindex(mix).values
    pr = pd.Series(rets.values @ (w / w.sum()), index=rets.index) if mix else pd.Series(dtype=float)
    years = (pr.index[-1] - pr.index[0]).days / 365.25 if len(pr) else 0
    span = "2 years" if years > 1.9 else f"since {pr.index[0]:%b %Y}" if len(pr) else ""
    curve = (1 + pr).cumprod()

    try:
        opt, onote = (port_models(rets), "") if len(mix) >= 2 and len(rets) > 30 else ({}, "")
    except Exception as e:
        loop_log("port models", e)
        opt, onote = {}, "The model weights could not be worked out for this mix."
    rows = pf.to_dict("records")
    for r in rows:
        for k_ in ("mv", "ms", "rp"):
            r[k_] = opt.get(k_, {}).get(r["ticker"])
        r["_cmd"] = f"{r['ticker']} DES"
        r["del"] = f"remove|PORT DEL {r['ticker']}"
    spy = spy.pct_change().reindex(pr.index).dropna()
    beta = float(np.cov(pr.reindex(spy.index), spy)[0, 1] / spy.var()) if len(spy) > 30 else None
    day = None if was else float((pf["value"] - pf["value"] / (1 + pf["d1"] / 100)).sum())
    k = [kpi("Total value", total, "money"), kpi("Today", day, "smoney"), kpi("Total P&L", float(pf["pnl"].sum()) if "pnl" in pf and pf["pnl"].notna().any() else None, "smoney")]
    if len(pr):
        k += [kpi(f"Yearly return, {span}", float((curve.iloc[-1] ** (252 / len(pr)) - 1) * 100), "spct1"), kpi("Ann. volatility", float(pr.std() * math.sqrt(252) * 100), "pct1"),
              kpi("Max drawdown", float((curve / curve.cummax() - 1).min() * 100), "spct1"), kpi("Beta vs SPY", beta)]
    cols = [("ticker", "Ticker", "cmd"), ("shares", "Shares", "num0" if (pf["shares"] % 1 == 0).all() else "num4"), ("cost", "Avg cost", "num2"), ("price", "Price", "num2"), ("d1", "1D", "spct2"), ("value", "Value", "num2"), ("weight", "Weight %", "num1"),
            ("pnl", "P&L", "snum2"), ("pnl_pct", "P&L %", "spct1"), ("mv", "Min-var %", "num1"), ("ms", "Max-Sharpe %", "num1"), ("rp", "Risk-parity %", "num1"), ("del", "", "cmdbtn")]
    bench = (1 + spy).cumprod()
    x = [d.strftime("%Y-%m-%d") for d in curve.index]
    c1 = chart([{"type": "scatter", "x": x, "y": curve.round(4).tolist(), "name": "Portfolio", "line": {"color": AMBER, "width": 2}},
                {"type": "scatter", "x": [d.strftime("%Y-%m-%d") for d in bench.index], "y": bench.round(4).tolist(), "name": "SPY", "line": {"color": GREY, "width": 1}}],
               {"showlegend": True, "legend": {"orientation": "h", "y": 1.15}}, 280, "Growth of 1 at today's weights vs SPY")
    c2 = chart([{"type": "pie", "labels": names, "values": pf["value"].round(0).tolist(), "hole": 0.55, "marker": {"colors": PALETTE}, "textinfo": "label+percent"}], {}, 280, "Allocation")
    notes = ["This is the SAMPLE portfolio. Add your own position below and the samples disappear."] if sample else []
    if bad:
        notes.append("No price data found for: " + ", ".join(bad) + ". Remove with PORT DEL TICKER.")
    if lost:
        notes.append("Left out, because the exchange rate did not load: " + ", ".join(lost) + ".")
    if fx_line:
        notes.append(fx_line)
    if young:
        notes.append(f"{', '.join(young)} {'has' if len(young) == 1 else 'have'} less than a year of prices, so {'it is' if len(young) == 1 else 'they are'} left out of the yearly figures and the comparison with SPY.")
    free = pf[pf["cost"].isna()]["ticker"].tolist() if "cost" in pf.columns else []
    if free and len(free) < len(pf):
        notes.append(f"Total P&L leaves out {', '.join(free)}: no cost typed in.")
    tabs = [{"param": "view", "options": PORT_VIEWS, "current": view}]
    if view == "Report card":
        ck, summary, cblocks = port_card(pf, names, pr, spy, total, rets)
        return {"title": "PORT", "sub": "report card", "tabs": tabs, "kpis": ck, "notes": split_notes + notes + [summary, "\"Your return since buying\" uses what you actually paid. Everything else asks a different question: how would today's exact mix have done if you had held it for the last year or two? "
                "So if you bought after a big drop, you can be up while the mix shows a loss. Flags: orange or red means worth a look, not that something is wrong."],
                "blocks": cblocks + ([c1] if len(pr) else []), "next": ["PORT", "CORR", "RISK"],
                "source": "Prices: yfinance. The mix and SPY are both with dividends. Sharpe uses the 3-month T-bill rate. Not advice."}
    if onote:
        notes.append(onote)
    return {"title": "PORT", "sub": "my portfolio", "tabs": tabs, "kpis": k, "notes": split_notes + notes, "blocks": [pform, table(rows, cols), grid(c1, c2) if len(pr) else c2],
            "source": "Prices: yfinance. P&L is without dividends, the yearly figures and SPY are with them. Min-variance, max-Sharpe and risk-parity columns are textbook models worked out from 2 years of past returns, not recommendations."}


# ------------------------------------------------------------------ TAPE: moving ticker and headline crawl
MACRO_WORDS = ("fed", "inflation", "cpi", "jobs", "payroll", "rate", "treasury", "yield", "tariff", "recession", "gdp", "oil", "opec", "dollar",
               "economy", "economic", "stocks", "wall street", "nasdaq", "s&p", "dow", "bond", "central bank", "powell", "unemployment", "debt", "shutdown")


def parse_news(raw, tag, n):
    out = []
    for x in (raw or [])[:n * 3]:
        c = x.get("content") if isinstance(x.get("content"), dict) else x
        title = c.get("title")
        url = ((c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) else None) or \
              ((c.get("clickThroughUrl") or {}).get("url") if isinstance(c.get("clickThroughUrl"), dict) else None) or c.get("link")
        when = c.get("pubDate") or c.get("displayTime")
        if not when and c.get("providerPublishTime"):
            when = dt.datetime.utcfromtimestamp(c["providerPublishTime"]).isoformat()
        pub = (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else c.get("publisher")
        if title and url:
            url = url if str(url).lower().startswith(("https://", "http://")) else ""  # the headline may stay, a strange address may not
            out.append({"title": title, "url": url, "when": str(when or "")[:19], "pub": pub or "", "tag": tag})
        if len(out) >= n:
            break
    return out


def port_tickers():
    try:
        raw = port_file().read_text(encoding="utf-8-sig")
        pf = pd.read_csv(io.StringIO(raw), comment="#")
        pf.columns = [c.strip().lower() for c in pf.columns]
        return [str(x).upper().strip() for x in pf[pf["shares"] > 0]["ticker"].tolist()][:12]
    except Exception:
        return []


def tape_news(pt):
    from concurrent.futures import ThreadPoolExecutor

    def grab(job):
        sym, tag, n = job
        try:
            return parse_news(yft(sym).news, tag, n)
        except Exception:
            return []
    jobs = [(s_, "MACRO", 8) for s_ in ("^GSPC", "^TNX", "CL=F", "DX-Y.NYB")] + [(s_, s_, 3) for s_ in pt[:8]]
    with ThreadPoolExecutor(8) as ex:
        res = [x for lst in ex.map(grab, jobs) for x in lst]
    macro = [x for x in res if x["tag"] == "MACRO"]
    hot = [x for x in macro if any(w in x["title"].lower() for w in MACRO_WORDS)] or macro
    mine = [x for x in res if x["tag"] != "MACRO"]
    seen, out = set(), []
    for x in sorted(hot, key=lambda r: r["when"], reverse=True)[:10] + sorted(mine, key=lambda r: r["when"], reverse=True)[:14]:
        key = x["title"].lower()[:60]
        if key not in seen:
            seen.add(key)
            out.append(x)
    return sorted(out, key=lambda r: r["when"], reverse=True)


# A page that was left open asks for the parts that have become old together with the minute's prices, so it stays right
# without asking more often.
TAPE_ALSO = {"today": lambda: today(), "home2": lambda: home2(), "ptab": lambda: ptab(), "mapHOME": lambda: market_map(a="HOME"),
             "mapNDX": lambda: market_map(a="NDX"), "mapMY": lambda: market_map(a="MY")}


def tape_part(k_):
    box = {}
    a_ = S.ASOF.set(box) if hasattr(S, "ASOF") else None
    # the last copy will do for a part of the page, but the account fills waiting orders: that one always waits for the real price,
    # also inside a request that asked for quick answers
    f_ = S.FAST.set(k_ != "ptab") if hasattr(S, "FAST") else None
    try:
        d_ = dict(TAPE_ALSO[k_]())
        d_["_mkt"] = 1 if market_open() else 0
        if box.get("old"):
            d_["_old"] = 1
        return d_
    except Exception as e:
        loop_log("tape part " + k_, e)
        return {"error": "busy"}
    finally:
        if f_ is not None:
            S.FAST.reset(f_)
        if a_ is not None:
            S.ASOF.reset(a_)


@fn("tape", "Moving ticker and headlines", "", ticker=False, hidden=True)
def tape(h="", also="", **kw):
    w, pt = wl_load(), port_tickers()
    names = list(dict.fromkeys(w + pt))
    try:
        quotes = [{"t": r["t"], "name": r["name"] or r["t"], "last": r["last"], "chg": r["d1"], "mine": r["t"] in pt} for r in perf_rows(names, closes(names, "1y"))]
    except RuntimeError:  # no price for any of them: the page says so and keeps the ones it has
        quotes = None
        _note_age(source_down() or time.time(), 60, stale=True)
    try:
        news = cached(("tapenews", tuple(pt)), 300, lambda: tape_news(pt))
    except Exception:
        news = []
    out = {"quotes": quotes, "news": news}
    try:  # the day in one sentence on Home follows the same minute as the prices beside it (one shared copy for everybody)
        out["mood"] = _today_mood()
    except Exception:
        pass
    if h:  # the stock in the page header, so the page needs one request a minute and not two
        try:
            out["h"] = quote(h)
        except Exception:
            pass
    parts = [k_ for k_ in dict.fromkeys(str(also or "").split(",")) if k_ in TAPE_ALSO][:3]
    if parts:
        out["also"] = {k_: tape_part(k_) for k_ in parts}
    return out


# ------------------------------------------------------------------ SUPPORT: feedback to whoever runs this community build
COMMUNITY_FILE = ROOT / "community.json"


def community():
    try:
        return json.loads(COMMUNITY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def app_version():
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        return "dev"


@fn("support", "Send a bug report, tip or feature idea", "SUPPORT your message", ticker=False, group="Help")
def support(t="", a="", text="", **kw):
    from urllib.parse import quote as q_
    msg = (text or kw.get("raw") or "").strip()
    c = community()
    url, repo = (c.get("support_form") or "").strip(), (c.get("repo") or "").strip()
    out = {"title": "SUPPORT", "sub": f"feedback · version {app_version()}", "notes": [], "source": ""}
    blocks = [form("SUPPORT {text}", [("text", "What broke, what is confusing, or what would you add?", "")], "Continue")]
    if msg:
        if len(msg) > 2000:
            raise ValueError("That is too long. Say it in up to 2,000 letters.")
        (DATA / "support").mkdir(exist_ok=True)
        book = DATA / "support" / "sent.md"
        if hosted() and (not a_day("support", 10) or (book.exists() and book.stat().st_size > 20_000_000)):
            raise ValueError("That is a lot of messages for one day, thank you. Send the next one tomorrow.")
        msg = " ".join(msg.split())
        with book.open("a", encoding="utf-8") as fh:
            fh.write(f"- {dt.datetime.now():%Y-%m-%d %H:%M}  {msg}\n")
        if url:
            full = f"{url}?prefill_Message={q_(msg)}&prefill_App+version={q_(app_version())}"
            out["open_url"] = full
            out["notes"].append("A short form just opened in your browser with your text filled in. Press Send feedback there to finish.")
            blocks.append({"type": "links", "items": [{"title": "Form did not open? Click here", "url": full, "meta": "Opens the feedback form"}]})
        else:
            out["notes"].append("Saved. The site owner reads these." if os.environ.get("RT_MODE") == "hosted" else "Saved on this PC (data\\support\\sent.md). No feedback form is connected to this copy.")
    blocks.append({"type": "text", "text": "Only what you type in the form is sent. Nothing about your portfolio, notes or settings is included."})
    if repo:
        blocks.append({"type": "links", "items": [{"title": "Prefer GitHub? Open an issue", "url": f"https://github.com/{repo}/issues/new", "meta": repo}]})
    out["blocks"] = blocks
    return out


@fn("version", "Version and update check", "", ticker=False, hidden=True)
def version(**kw):
    repo = (community().get("repo") or "").strip()
    local = app_version()

    def latest():
        r = requests.get(f"https://raw.githubusercontent.com/{repo}/main/VERSION", timeout=10, headers=UA)
        r.raise_for_status()
        return r.text.strip()[:20]
    remote = None
    if repo:
        try:
            remote = cached(("latest", repo), 6 * 3600, latest)
        except Exception:
            remote = None
    key = lambda v: tuple(int(x) for x in v.split(".") if x.isdigit())
    newer = bool(remote and key(remote) > key(local)) and not hosted()
    return {"local": local, "latest": remote, "update": newer, "repo": repo}

# ------------------------------------------------------------------ options positioning: shared chain loader for GEX and FLOW
OPT_ALIAS = {"SPX": "^SPX", "NDX": "^NDX", "RUT": "^RUT", "VIX": "^VIX", "NQ": "^NDX", "ES": "^SPX", "NQ=F": "^NDX", "ES=F": "^SPX", "^GSPC": "^SPX",
             "MNQ=F": "^NDX", "MES=F": "^SPX", "RTY=F": "^RUT", "M2K=F": "^RUT"}
IDX_WORDS = {"^NDX": "the Nasdaq 100 (NDX)", "^SPX": "the S&P 500 (SPX)", "^RUT": "the Russell 2000 (RUT)"}


def fut_gap(t, spot):
    """How far a future stands above the index whose options it borrows, and what the future costs now. Two times None when that cannot be said."""
    import rt_plan
    try:
        bars = rt_plan.get_bars(t, "5m")
        gap = rt_plan.index_gap(bars, spot, et_now())
        return (gap, bars[-1][4]) if gap is not None and abs(gap) < spot * .05 else (None, None)
    except Exception as e:
        loop_log("future over index", e)
        return None, None


def fut_say(t0, t, gap=None):
    s = f"Free data has no options on {t0[:-2]} itself, so these are the options on its index, {IDX_WORDS.get(t, t)}."
    if gap is None:
        return s
    n = f"{abs(gap):,.0f} points"
    return s + (f" {t0[:-2]} stands about {n} {'above' if gap > 0 else 'below'} the index: {'add' if gap > 0 else 'take off'} that to find a strike on the {t0[:-2]} chart." if abs(gap) >= 1 else "")


def fut_page(t0, t, d, say=None):
    """An option page somebody opened for a future: it says whose options these are, and the future stays the one on screen."""
    if not t0.endswith("=F") or t0 == t:
        return d
    say = say or fut_say(t0, t, fut_gap(t0, opt_spot(t))[0])
    old, new = t + " ", t0 + " "
    d["ctx"], d["title"], d["next"] = t0, d["title"].replace(old, new, 1), [x.replace(old, new, 1) for x in d.get("next") or []]
    for b in d["blocks"]:
        for r in b.get("rows") or [] if b.get("type") == "table" else []:
            for k_, v in r.items():
                if isinstance(v, str) and "|" + old in v:
                    r[k_] = v.replace("|" + old, "|" + new)
    if d.get("notes") and d.get("when") == d["notes"][0]:
        d["when"] = d["notes"][0] = f"{say} {d['when']}"
    else:
        d["notes"] = [say, *(d.get("notes") or [])]
    return d


OPT_DAYS = 45           # how far ahead gamma, walls and flow look
OPT_KEEP = 4 * 86400    # a chain saved during trading is good for a long weekend, no longer
_OPTPRUNE = {"at": 0.0}


def opt_close(e):
    """When the options of this expiry stop trading, New York time."""
    return dt.datetime.combine(dt.date.fromisoformat(e), dt.time(13 if e in PAPER_EARLY else 16), tzinfo=et_now().tzinfo)


def opt_years(e, now=None):
    """Time left in years, by the minute, never less than a quarter of an hour."""
    return max((opt_close(e) - (now or et_now())).total_seconds(), 900) / (365 * 86400)


def opt_weeks(exps):
    """The last expiry of each week: Friday, or Thursday when Friday is a holiday."""
    out = {}
    for e in sorted(exps):
        out[dt.date.fromisoformat(e).isocalendar()[:2]] = e
    return list(out.values())


def opt_pick(every, now=None):
    """Which expiries to read: the next five and the end of every week up to 45 days, at most 11 requests. What stopped trading is left out."""
    now = now or et_now()
    alive, end = [e for e in sorted(every) if opt_close(e) > now], (now.date() + dt.timedelta(days=OPT_DAYS)).isoformat()
    return sorted({e for e in alive[:5] + opt_weeks(alive) if e <= end})[:11] or alive[:2]


def opt_buttons(exps, cur, now=None):
    """The expiries to choose from: the next eight, the end of every week for 60 days, then the monthly ones."""
    now = now or et_now()
    alive, end = [e for e in sorted(exps) if opt_close(e) > now], (now.date() + dt.timedelta(days=60)).isoformat()
    monthly = [e for e in alive if options_day(int(e[:4]), int(e[5:7])).isoformat() == e]
    return sorted(set(alive[:8] + [e for e in opt_weeks(alive) if e <= end] + monthly[:14]) | {cur})


def opt_rows(t, e):
    """One expiry from Yahoo: rows [expiry, days, 'C'|'P', strike, oi, volume, iv, last, bid, ask], and when an option last traded (unix time or None)."""
    ch, days, out, at = yft(t).option_chain(e), max((dt.date.fromisoformat(e) - et_now().date()).days, 0), [], 0
    for side, df in (("C", ch.calls), ("P", ch.puts)):
        col = lambda k_: df[k_] if k_ in df else [None] * len(df)
        for k_, oi, vol, iv, last, bid, ask in zip(df["strike"], col("openInterest"), col("volume"), col("impliedVolatility"), col("lastPrice"), col("bid"), col("ask")):
            r = [num(oi) or 0.0, num(vol) or 0.0, num(iv) or 0.0, num(last) or 0.0, num(bid) or 0.0, num(ask) or 0.0]
            if num(k_) and any(r[i] for i in (0, 1, 4, 5)):
                out.append([e, days, side, num(k_)] + r)
        if "lastTradeDate" in df and len(df):
            m = pd.to_datetime(df["lastTradeDate"], utc=True).max()
            at = max(at, 0 if pd.isna(m) else int(m.timestamp()))
    return out, at or None


def opt_quoted(rows, spot):
    """Do most options near the price have a bid and an ask? Before the open and at night Yahoo often has none, and fills in volatilities that mean nothing."""
    first = sorted({r[0] for r in rows})[:2]
    near = [r for r in rows if r[0] in first and abs(r[3] / spot - 1) <= 0.05] or sorted((r for r in rows if r[0] in first), key=lambda r: abs(r[3] - spot))[:8]
    return bool(near) and sum(1 for r in near if r[8] > 0 and r[9] > 0) * 2 >= len(near)


def opt_asof(at, now=None):
    """When quotes that exist are from: at the latest trade, but while stocks trade not more than 15 minutes ago, else at least the last close."""
    now = now or et_now()
    if market_open(now):
        t0 = now - dt.timedelta(minutes=15)
        since = dt.datetime.combine(now.date(), dt.time(9, 30), tzinfo=now.tzinfo)
        return max(at or 0, int(t0.timestamp())) if t0 >= since or not at else at
    d = now.date()
    while not _trading_day(d) or opt_close(d.isoformat()) > now:
        d -= dt.timedelta(days=1)
    return max(at or 0, int(opt_close(d.isoformat()).timestamp()))


def _opt_file(t):
    return DATA / "chains" / (re.sub(r"[^A-Z0-9]", "_", t.upper()) + ".json.gz")


def opt_save(t, ch):
    """Keep the last chain from trading hours: small, one file per stock, old ones go."""
    import gzip
    f, now = _opt_file(t), time.time()
    try:
        if f.exists() and now - f.stat().st_mtime < 600:
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.tmp")
        tmp.write_bytes(gzip.compress(json.dumps({"saved": now, **ch}, separators=(",", ":")).encode(), 6))
        os.replace(tmp, f)
        if now - _OPTPRUNE["at"] > 3600:
            _OPTPRUNE["at"] = now
            for x in f.parent.iterdir():
                if now - x.stat().st_mtime > OPT_KEEP:
                    x.unlink(missing_ok=True)
    except OSError as e:
        loop_log("save option chain", e)


def opt_saved(t):
    import gzip
    try:
        d = json.loads(gzip.decompress(_opt_file(t).read_bytes()))
        return d if time.time() - d["saved"] < OPT_KEEP and opt_live(d["rows"]) else None
    except Exception:
        return None


def opt_load(t):
    """The option chain every option page works from: {rows, at: when it is from, spot: the price it goes with, state}. Kept 15 minutes, shared by everybody.
    state: ok, saved (no quotes right now, so the last chain from trading hours) or rough (no quotes and none saved)."""
    def load():
        exps = opt_pick(list(yft(t).options or []))
        if not exps:
            raise ValueError(f"No listed options found for {t}.")

        def one(e):
            try:
                return opt_rows(t, e)
            except Exception:
                return [], None
        got = pmap(one, exps, 3)
        rows, at, spot = [r for g in got for r in g[0]], max((g[1] or 0 for g in got), default=0), opt_spot(t)
        if not rows:
            raise ValueError(f"Yahoo did not return option data for {t} right now. Try again in a minute.")
        if not opt_quoted(rows, spot):
            old = opt_saved(t)
            return {**{k_: old[k_] for k_ in ("rows", "at", "spot")}, "state": "saved"} if old else {"rows": rows, "at": at or None, "spot": spot, "state": "rough"}
        for r in rows:
            if not (r[8] > 0 and r[9] > 0):
                r[6] = 0.0  # a volatility without a price behind it
        ch = {"rows": rows, "at": opt_asof(at), "spot": spot}
        if market_open():
            opt_save(t, ch)
        return {**ch, "state": "ok"}
    return cached(("optchain3", t), 900, load)


def opt_live(rows, now=None):
    """The rows whose options still trade, with the days left as of today."""
    now, out = now or et_now(), []
    days = {e: (dt.date.fromisoformat(e) - now.date()).days for e in {r[0] for r in rows} if opt_close(e) > now}
    for r in rows:
        if r[0] in days:
            out.append(r if r[1] == days[r[0]] else [r[0], days[r[0]]] + r[2:])
    return out


def opt_chain(t):
    """Rows of the option chain that still trade: [expiry, days, 'C'|'P', strike, oi, volume, iv, last, bid, ask]."""
    rows = opt_live(opt_load(t)["rows"])
    if not rows:
        raise ValueError(f"Yahoo did not return option data for {t} right now. Try again in a minute.")
    return rows


def opt_when(ch):
    """From when the option prices on a page are, in one or two sentences."""
    d = dt.datetime.fromtimestamp(ch["at"], et_now().tzinfo) if ch.get("at") else None
    when = f"Option prices from {d:%a, %b} {d.day}, {d.hour % 12 or 12}:{d:%M} {'AM' if d.hour < 12 else 'PM'} New York." if d else "Yahoo does not say from when these option prices are."
    if ch["state"] == "saved":
        return when + " There are no quotes right now, so this is the last chain from trading hours."
    if ch["state"] == "rough":
        return when + " Yahoo has no bid and ask prices right now, so everything here is a rough guess until trading starts."
    return when


def opt_day_word(ch):
    """The day the volume on a page is from: Today, or Tuesday."""
    d = dt.datetime.fromtimestamp(ch["at"], et_now().tzinfo).date() if ch.get("at") else None
    return "The last trading day" if d is None else "Today" if d == et_now().date() else f"{d:%A}"


def day_text(e):
    d = dt.date.fromisoformat(e)
    return f"{d:%a, %b} {d.day}" + (f", {d.year}" if (d - et_now().date()).days > 300 else "")


# ---- one expected move for the whole site: what the call plus the put nearest to the price cost
def opt_sessions(day, now=None):
    """Trading sessions left until the close of that day, today's by the part that is left."""
    now = now or et_now()
    n, d = 0.0, now.date()
    while d <= day:
        if _trading_day(d):
            a_, b_ = dt.datetime.combine(d, dt.time(9, 30), tzinfo=now.tzinfo), opt_close(d.isoformat())
            n += 1.0 if now <= a_ else max(0.0, (b_ - now) / (b_ - a_))
        d += dt.timedelta(days=1)
    return n


def straddle_sd(cost, off):
    """How far the price usually ends up (one standard deviation, two times in three) when a call plus a put cost this much and their strike is `off` away
    from the price. With the strike right at the price it is 1.25 times the cost."""
    if cost <= abs(off) * 1.0001:
        return None  # nothing in it but what it is worth already
    lo, hi = 0.0, cost * 1.3
    for _ in range(50):
        s_ = (lo + hi) / 2
        x = off / s_
        if s_ * (2 * math.exp(-x * x / 2) / math.sqrt(2 * math.pi) + x * math.erf(x / math.sqrt(2))) < cost:
            lo = s_
        else:
            hi = s_
    return (lo + hi) / 2


def opt_sd(rows, spot, e):
    """The move priced until expiry e, in the stock's own points, from the strikes just below and above the price. None without prices."""
    px, sd = {}, {}
    for r in rows:
        if r[0] == e:
            v = (r[8] + r[9]) / 2 if r[8] > 0 and r[9] > 0 else r[7]
            if v > 0:
                px.setdefault(r[3], {})[r[2]] = v
    ks = [k_ for k_, v in px.items() if len(v) == 2 and abs(k_ / spot - 1) < 0.1]
    lo, hi = max((k_ for k_ in ks if k_ <= spot), default=None), min((k_ for k_ in ks if k_ >= spot), default=None)
    for k_ in {lo, hi} - {None}:
        sd[k_] = straddle_sd(px[k_]["C"] + px[k_]["P"], spot - k_)
    a_, b_ = sd.get(lo), sd.get(hi)
    if not a_ or not b_:
        return a_ or b_
    return a_ if lo == hi else (a_ * (hi - spot) + b_ * (spot - lo)) / (hi - lo)   # the nearer strike counts more


def opt_day(now=None):
    """The day a one-day move is about: today until the close, then the next trading day."""
    now = now or et_now()
    d = now.date()
    if _trading_day(d) and opt_close(d.isoformat()) > now:
        return d
    d += dt.timedelta(days=1)
    while not _trading_day(d):
        d += dt.timedelta(days=1)
    return d


def opt_move(ch, day=None, n=1.0, now=None):
    """The move options are pricing for n trading sessions that end at the close of `day` (default: one whole day): {pct, day, exp}, or None.
    Taken from the first expiry on or after that day that has at least a quarter of a session left, scaled by the square root of the sessions."""
    now = now or et_now()
    day = day or opt_day(now)
    for e in sorted({r[0] for r in ch["rows"] if r[0] >= day.isoformat()}):
        left = opt_sessions(dt.date.fromisoformat(e), now)
        sd = opt_sd(ch["rows"], ch["spot"], e) if left >= 0.25 else None
        if sd:
            return {"pct": sd * math.sqrt(n / left) / ch["spot"] * 100, "day": day.isoformat(), "exp": e}
    return None


def opt_spot(t):
    try:
        v = metrics(t)["price"]
        if v:
            return float(v)
    except Exception:
        pass
    return float(daily(t)[0]["close"].iloc[-1])


def bs_gamma(S, K, T_, iv, r=0.045):
    """Black-Scholes gamma, vectorised. Zero where inputs are unusable."""
    S, K, T_, iv = (np.asarray(x, dtype=float) for x in (S, K, T_, iv))
    ok_ = (iv > 0.01) & (T_ > 0) & (K > 0) & (S > 0)
    iv_, T2 = np.where(ok_, iv, 1.0), np.where(ok_, T_, 1.0)
    d1 = (np.log(np.where(ok_, S / np.where(K > 0, K, 1.0), 1.0)) + (r + 0.5 * iv_ ** 2) * T2) / (iv_ * np.sqrt(T2))
    g = np.exp(-0.5 * d1 ** 2) / math.sqrt(2 * math.pi) / (S * iv_ * np.sqrt(T2))
    return np.where(ok_, g, 0.0)


def gex_calc(rows, spot, now=None):
    left = {e: opt_years(e, now) for e in {r[0] for r in rows}}
    a_ = np.array([[left[r[0]], 1.0 if r[2] == "C" else -1.0, r[3], r[4], r[6]] for r in rows if r[3]], dtype=float)
    T_, sign, K, oi, iv = a_.T
    gex = sign * bs_gamma(spot, K, T_, iv) * oi * 100 * spot * spot * 0.01   # $ of dealer hedging per 1% move, calls +, puts -
    by = {}
    for k_, g_, sg in zip(K, gex, sign):
        d = by.setdefault(float(k_), [0.0, 0.0])
        d[0 if sg > 0 else 1] += float(g_)
    grid = spot * np.linspace(0.85, 1.15, 121)
    prof = np.array([float(np.sum(sign * bs_gamma(s_, K, T_, iv) * oi * 100 * s_ * s_ * 0.01)) for s_ in grid])
    flip = None
    cross = [i for i in range(len(grid) - 1) if prof[i] == 0 or prof[i] * prof[i + 1] < 0]
    if cross:
        i = min(cross, key=lambda i_: abs(grid[i_] - spot))
        x0, x1, y0, y1 = grid[i], grid[i + 1], prof[i], prof[i + 1]
        flip = float(x0 if y1 == y0 else x0 - y0 * (x1 - x0) / (y1 - y0))
    return float(gex.sum()), by, flip, grid, prof


@fn("gex", "Gamma exposure: dealer positioning by strike, call wall, put wall, flip level", "SPY GEX · QQQ GEX · SPX GEX · AAPL GEX")
def gex(t="", a="", **kw):
    t0 = T(t)
    t = OPT_ALIAS.get(t0, t0)
    ch, rows = opt_load(t), opt_chain(t)
    spot, gap, say = opt_spot(t), 0.0, None
    if t0.endswith("=F"):  # a future: the levels of its index, moved to where the future trades
        up_, now_ = fut_gap(t0, spot)
        if up_ is not None:
            spot, gap = now_ - up_, up_
            say = fut_say(t0, t) + f" The levels are moved {'up' if gap > 0 else 'down'} by {abs(gap):,.0f} points to fit {t0[:-2]}."
    total, by, flip, grid, prof = gex_calc(rows, spot)
    if gap:
        by = {round(k_ + gap): v for k_, v in by.items()}  # whole points
        spot, flip, grid = spot + gap, flip + gap if flip else flip, [float(x) + gap for x in grid]
    near = {k_: v for k_, v in by.items() if 0.88 * spot <= k_ <= 1.12 * spot} or by
    ks = sorted(near)
    above = {k_: v for k_, v in near.items() if k_ >= spot} or near   # call wall = biggest call gamma at or above price (resistance)
    below = {k_: v for k_, v in near.items() if k_ <= spot} or near   # put wall = biggest put gamma at or below price (support)
    call_wall = max(above, key=lambda k_: above[k_][0])
    put_wall = min(below, key=lambda k_: below[k_][1])
    exps = sorted({r[0] for r in rows})
    k = [kpi("Net gamma, $ per 1% move", total, "big"), kpi("Spot", spot), kpi("Gamma flip", flip), kpi("Call wall", call_wall), kpi("Put wall", put_wall),
         kpi("Spot vs flip", (spot / flip - 1) * 100 if flip else None, "spct1")]
    c1 = chart([{"type": "bar", "x": ks, "y": [near[k_][0] for k_ in ks], "name": "Calls", "marker": {"color": UP}},
                {"type": "bar", "x": ks, "y": [near[k_][1] for k_ in ks], "name": "Puts", "marker": {"color": DN}}],
               {"barmode": "relative", "showlegend": True, "legend": {"orientation": "h", "y": 1.12}, "xaxis": {"title": "Strike"},
                "shapes": [{"type": "line", "x0": spot, "x1": spot, "yref": "paper", "y0": 0, "y1": 1, "line": {"color": WHITE, "width": 1, "dash": "dot"}}]}, 340,
               "Gamma by strike (dotted line = current price)")
    c2 = chart([{"type": "scatter", "x": [float(x) for x in grid], "y": [float(y) for y in prof], "line": {"color": AMBER, "width": 2}, "name": "Net gamma"}],
               {"xaxis": {"title": "If price moves to"}, "shapes": [{"type": "line", "x0": spot, "x1": spot, "yref": "paper", "y0": 0, "y1": 1, "line": {"color": WHITE, "width": 1, "dash": "dot"}},
                                                                    {"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": 0, "y1": 0, "line": {"color": GREY, "width": 1}}]}, 260,
               "Net gamma at other price levels (where it crosses zero is the flip)")
    top = sorted(near.items(), key=lambda kv: abs(kv[1][0]) + abs(kv[1][1]), reverse=True)[:12]
    trows = [{"k": k_, "c": v[0], "p": v[1], "net": v[0] + v[1], "dist": (k_ / spot - 1) * 100} for k_, v in sorted(top)]
    imp = opt_move(ch)
    regime = ("Positive gamma: dealers tend to sell rallies and buy dips, which usually dampens moves." if total > 0 else
              "Negative gamma: dealers tend to sell into drops and buy into rallies, which can amplify moves.")
    when = f"{opt_when(ch)} Counts the options that expire by {day_text(exps[-1])}."
    notes = [when, regime + (f" The flip is near {flip:,.2f}." if flip else ""),
             "Assumes dealers bought the calls and sold the puts. Nobody outside can check that. Open interest updates once a day, so this is a map of positioning, not a live signal."]
    if imp:
        notes.append(f"Expected move on {day_text(imp['day'])}: about \u00b1{imp['pct']:.1f}%, two days in three. From what the options that expire {day_text(imp['exp'])} cost.")
    return fut_page(t0, t, {"title": f"{t} GEX", "sub": "gamma exposure", "ctx": t, "imp": imp, "when": when, "kpis": k, "kpis_after": True, "notes": notes, "next": [f"{t} FLOW", f"{t} OMON"],
            "blocks": [c1, c2, table(trows, [("k", "Strike", "num2"), ("dist", "From spot", "spct1"), ("c", "Call gamma $", "big"), ("p", "Put gamma $", "big"), ("net", "Net $", "big")], title="Biggest strikes")],
            "source": f"Our calculation from Yahoo option chains (open interest and implied vol), expiries {exps[0]} to {exps[-1]}. Black-Scholes gamma, 4.5% rate. Not advice."}, say)


# ------------------------------------------------------------------ FLOW: free order-flow proxies (options activity + FINRA short volume)
FINRA_DIR = DATA / "finra"


def finra_day(d):
    """One day's short volume of all stocks (half a megabyte) as a file on disk, or None when there is none for that day. Every worker used to keep
    a month of these in memory for the twenty numbers one page shows."""
    f = FINRA_DIR / f"{d:%Y%m%d}.txt"
    if f.exists():
        return f

    def load():
        r = requests.get(f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{d:%Y%m%d}.txt", headers=UA, timeout=25)
        if r.status_code in (403, 404):  # weekend, holiday, or not out yet
            return "none"
        r.raise_for_status()
        if "|" not in r.text[:200]:
            raise ValueError("not a short volume file")
        FINRA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(r.text, encoding="utf-8")
        os.replace(tmp, f)
        for old in sorted(FINRA_DIR.glob("*.txt"))[:-40]:
            old.unlink(missing_ok=True)
        return "file"
    cached(("finraday", d.isoformat()), 86400 if d < dt.date.today() - dt.timedelta(days=1) else 1800, load)
    return f if f.exists() else None


def finra_short(t, days=20):
    sym = t.replace("-", "/").upper()

    def day(d):
        try:
            f = finra_day(d)
            m = f and re.search(rf"^\d+\|{re.escape(sym)}\|([\d.]+)\|[\d.]*\|([\d.]+)", f.read_text(encoding="utf-8"), re.M)
            return d, {sym: [float(m[1]), float(m[2])]} if m else {}
        except Exception:
            return d, {}
    from concurrent.futures import ThreadPoolExecutor
    ds, d = [], dt.date.today()
    while len(ds) < days + 4:
        if d.weekday() < 5:
            ds.append(d)
        d -= dt.timedelta(days=1)
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(day, ds))
    return [{"date": d_.isoformat(), "short": m[sym][0], "total": m[sym][1], "pct": m[sym][0] / m[sym][1] * 100 if m[sym][1] else None} for d_, m in sorted(res) if sym in m][-days:]


@fn("flow", "Options activity and short-selling volume: where the unusual trading is", "AAPL FLOW · SPY FLOW")
def flow(t="", a="", **kw):
    t0 = T(t)
    t = OPT_ALIAS.get(t0, t0)
    chd = opt_load(t)
    rows, spot, day = opt_live(chd["rows"]) or chd["rows"], chd["spot"], opt_day_word(chd)
    today = day == "Today"
    cv = sum(r[5] for r in rows if r[2] == "C")
    pv = sum(r[5] for r in rows if r[2] == "P")
    co = sum(r[4] for r in rows if r[2] == "C")
    po = sum(r[4] for r in rows if r[2] == "P")
    cprem = sum(r[5] * r[7] * 100 for r in rows if r[2] == "C")
    pprem = sum(r[5] * r[7] * 100 for r in rows if r[2] == "P")
    un = []
    for e, days, side, k_, oi, vol, iv, last, *_ in rows:
        if vol >= 500 and vol > 1.5 * max(oi, 1) and last > 0:
            un.append({"exp": e, "side": "Call" if side == "C" else "Put", "k": k_, "dist": (k_ / spot - 1) * 100, "vol": vol, "oi": oi, "ratio": vol / max(oi, 1), "prem": vol * last * 100, "iv": iv * 100})
    un = sorted(un, key=lambda r: r["prem"], reverse=True)[:25]
    k = [kpi("Put/call volume", pv / cv if cv else None), kpi("Put/call open interest", po / co if co else None), kpi("Call volume", cv, "num0"), kpi("Put volume", pv, "num0"),
         kpi("Call premium traded", cprem, "big"), kpi("Put premium traded", pprem, "big")]
    blocks = [table(un, [("exp", "Expiry", "date"), ("side", "Type", "text"), ("k", "Strike", "num2"), ("dist", "From spot", "spct1"), ("vol", "Volume", "num0"), ("oi", "Open interest", "num0"),
                         ("ratio", "Vol / OI", "num1"), ("prem", "Premium $", "big"), ("iv", "IV %", "num1")], title="Unusual options activity (volume well above open interest)")
              if un else {"type": "text", "title": "Unusual options activity", "text": f"Nothing unusual{' today' if today else ''}: no contract {'has traded' if today else 'traded'} well above its open interest."}]
    bys = {}
    for e, days, side, k_, oi, vol, *_ in rows:
        if 0.85 * spot <= k_ <= 1.15 * spot:
            d = bys.setdefault(k_, [0.0, 0.0])
            d[0 if side == "C" else 1] += vol
    ks = sorted(bys)
    if ks:
        blocks.append(chart([{"type": "bar", "x": ks, "y": [bys[x][0] for x in ks], "name": "Call volume", "marker": {"color": UP}},
                             {"type": "bar", "x": ks, "y": [-bys[x][1] for x in ks], "name": "Put volume", "marker": {"color": DN}}],
                            {"barmode": "relative", "showlegend": True, "legend": {"orientation": "h", "y": 1.12}, "xaxis": {"title": "Strike"},
                             "shapes": [{"type": "line", "x0": spot, "x1": spot, "yref": "paper", "y0": 0, "y1": 1, "line": {"color": WHITE, "width": 1, "dash": "dot"}}]}, 280, f"{day}'s option volume by strike"))
    notes = [opt_when(chd) + ("" if today else f" The volume is {day[0].lower() + day[1:] if day.startswith('The') else day}'s."),
             f"Volume above open interest means new positions were opened {'today' if today else 'that day'}. It does not say whether they were bought or sold, or whether they are a bet or a hedge."]
    src = f"Options: Yahoo chains via yfinance, expiries to {day_text(max(r[0] for r in rows))}."
    if not t.startswith("^"):
        try:
            sv = finra_short(t)
        except Exception:
            sv = []
        if sv:
            avg = sum(x["pct"] for x in sv if x["pct"] is not None) / max(1, len([x for x in sv if x["pct"] is not None]))
            k += [kpi(f"Short volume, {sv[-1]['date'][5:]}", sv[-1]["pct"], "pct1"), kpi(f"Short volume, {len(sv)}-day avg", avg, "pct1")]
            blocks.append(chart([{"type": "bar", "x": [x["date"] for x in sv], "y": [x["pct"] for x in sv], "name": "Short volume %", "marker": {"color": AMBER}}],
                                {"yaxis": {"ticksuffix": "%"}}, 240, "Share of each day's off-exchange volume that was sold short"))
            notes.append("Short volume is not short interest: market makers short constantly to fill buy orders, so 40 to 50% is normal. Watch for changes from a stock's own average.")
            src += " Short volume: FINRA daily short sale volume files (off-exchange trades)."
    notes.append("This is not a live tape. Real order flow (footprint, delta, depth) needs a paid exchange feed.")
    return fut_page(t0, t, {"title": f"{t} FLOW", "sub": "options and short-sale flow", "ctx": t, "when": notes[0], "kpis": k, "notes": notes, "next": [f"{t} GEX", f"{t} OMON"], "blocks": blocks, "source": src + " Delayed data. Not advice."})


# ------------------------------------------------------------------ CAL: what is coming up (earnings for my stocks, Fed, data releases, auctions)
MONTHS = {m_: i for i, m_ in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], 1)}
BLS_KEEP = ("Consumer Price Index", "Employment Situation", "Producer Price Index", "Job Openings and Labor Turnover")
BLS_NICE = {"Consumer Price Index": "CPI inflation", "Employment Situation": "Jobs report", "Producer Price Index": "PPI inflation", "Job Openings and Labor Turnover": "Job openings (JOLTS)"}
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}


def fomc_dates():
    import re

    def load():
        r = requests.get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", headers=BROWSER_UA, timeout=25)
        r.raise_for_status()
        html = r.text
        out = []
        for part in re.split(r"(?=(?:>|\s)20\d\d FOMC Meetings)", html):
            y = re.search(r"(20\d\d) FOMC Meetings", part)
            if not y:
                continue
            for mo, dd in re.findall(r"fomc-meeting__month[^>]*>\s*(?:<strong>)?\s*([A-Za-z/]+).*?fomc-meeting__date[^>]*>\s*([0-9]+(?:-[0-9]+)?)", part, flags=re.S):
                mname = next((m_ for m_ in MONTHS if m_.startswith(mo.split("/")[-1][:3])), None)
                if not mname:
                    continue
                last_day = int(dd.split("-")[-1])
                try:
                    out.append(dt.date(int(y.group(1)), MONTHS[mname], last_day).isoformat())
                except ValueError:
                    pass
        if not out:
            raise ValueError("no meeting dates on the Fed's page")
        return sorted(set(out))
    return cached(("fomc",), 86400, load, disk=True)


def bls_dates():
    def load():
        txt = requests.get("https://www.bls.gov/schedule/news_release/bls.ics", headers=BROWSER_UA, timeout=25).text
        out, cur = [], {}
        for line in txt.replace("\r\n ", "").splitlines():
            if line.startswith("BEGIN:VEVENT"):
                cur = {}
            elif line.startswith("SUMMARY"):
                cur["s"] = line.split(":", 1)[1].strip()
            elif line.startswith("DTSTART"):
                cur["d"] = line.split(":", 1)[1].strip()[:8]
            elif line.startswith("END:VEVENT") and cur.get("s") and cur.get("d"):
                hit = next((k_ for k_ in BLS_KEEP if cur["s"].startswith(k_)), None)
                if hit:
                    out.append([f"{cur['d'][:4]}-{cur['d'][4:6]}-{cur['d'][6:8]}", BLS_NICE[hit]])
        if not out:
            raise ValueError("BLS schedule not available")
        return out
    return cached(("blscal2",), 86400, load, disk=True)


def earnings_date(t):
    def load():
        try:
            c = yft(t).calendar
            ds = c.get("Earnings Date") if isinstance(c, dict) else None
            ds = [d_ for d_ in (ds or []) if d_]
            return str(ds[0])[:10] if ds else None
        except Exception:
            return None
    return cached(("earn", t), 6 * 3600, load, disk=True, swr=3 * 86400)


FRED_RELEASES = [  # (words in FRED's release name, what we call it, how much it usually moves markets)
    ("consumer price index", "CPI inflation", "High"), ("employment situation", "Jobs report (payrolls, unemployment)", "High"),
    ("gross domestic product", "GDP", "High"), ("personal income and outlays", "PCE inflation and spending", "High"),
    ("producer price index", "PPI inflation", "Medium"), ("advance monthly sales for retail", "Retail sales", "Medium"),
    ("job openings and labor turnover", "Job openings (JOLTS)", "Medium"), ("unemployment insurance weekly claims", "Weekly jobless claims", "Low"),
    ("industrial production", "Industrial production", "Low"), ("new residential construction", "Housing starts", "Low"),
    ("university of michigan", "Consumer sentiment (Michigan)", "Low"), ("employment cost index", "Employment cost index", "Medium"),
]


BLS_2027 = """2027-01-05 J|2027-01-08 E|2027-01-13 C|2027-01-14 P|2027-01-29 K|2027-02-02 J|2027-02-05 E|2027-02-11 C|2027-02-12 P|2027-03-05 E|2027-03-09 J|2027-03-10 C|2027-03-12 P|
2027-03-30 J|2027-04-02 E|2027-04-13 C|2027-04-14 P|2027-04-30 K|2027-05-04 J|2027-05-07 E|2027-05-12 C|2027-05-13 P|2027-06-02 J|2027-06-04 E|2027-06-10 C|2027-06-11 P|2027-06-29 J|
2027-07-02 E|2027-07-14 C|2027-07-15 P|2027-07-30 K|2027-08-03 J|2027-08-06 E|2027-08-10 P|2027-08-11 C|2027-08-31 J|2027-09-03 E|2027-09-10 P|2027-09-14 C|2027-10-05 J|2027-10-08 E|
2027-10-14 C|2027-10-15 P|2027-10-29 K|2027-11-02 J|2027-11-05 E|2027-11-10 C|2027-11-12 P|2027-12-01 J|2027-12-03 E|2027-12-10 C|2027-12-15 P"""
BLS_NAMES = {"E": ("Jobs report (payrolls, unemployment)", "High"), "C": ("CPI inflation", "High"), "P": ("PPI inflation", "Medium"),
             "J": ("Job openings (JOLTS)", "Medium"), "K": ("Employment cost index", "Medium")}


def bls_official():
    """BLS's published 2027 schedule (bls.gov/schedule/2027). Update once a year when BLS posts the next one."""
    out = []
    for item in BLS_2027.replace("\n", "").split("|"):
        d_, k_ = item.strip().split()
        out.append([d_, *BLS_NAMES[k_]])
    return out


ECON_TIME = {"Weekly jobless claims": "8:30 AM", "Job openings (JOLTS)": "10:00 AM", "Consumer sentiment (Michigan)": "10:00 AM",
             "Industrial production": "9:15 AM", "Housing starts": "8:30 AM"}


def fred_key():
    rt_config.load_env()
    return os.environ.get("FRED_API_KEY", "").strip()


def econ_dates(days=60):
    """Upcoming release dates for the big US economic reports, from FRED (needs a free FRED_API_KEY)."""
    key = fred_key()
    if not key:
        return None

    def load():
        today = dt.date.today()
        # Future dates only come back with an open-ended real-time window (FRED's documented pattern for release calendars).
        r = requests.get("https://api.stlouisfed.org/fred/releases/dates", timeout=25, params={
            "api_key": key, "file_type": "json", "realtime_start": today.isoformat(), "realtime_end": "9999-12-31",
            "include_release_dates_with_no_data": "true", "sort_order": "asc", "limit": 1000})
        r.raise_for_status()
        out = []
        last = (today + dt.timedelta(days=days)).isoformat()
        for x in r.json().get("release_dates", []):
            nm = str(x.get("release_name", "")).lower().strip()
            d_ = str(x.get("date", ""))
            if not (today.isoformat() <= d_ <= last):
                continue
            hit = next((f for f in FRED_RELEASES if nm.startswith(f[0])), None)  # starts with: "State Unemployment Insurance..." must not match
            if hit:
                out.append([d_, hit[1], hit[2]])
        seen, uniq = set(), []
        for d_, w_, imp in out:
            if (d_, w_) not in seen:
                seen.add((d_, w_))
                uniq.append([d_, w_, imp])
        return uniq
    return cached(("fredrel2", days), 6 * 3600, load, disk=True)


def earn_rows(t):
    df = yft(t).get_earnings_dates(limit=20)
    out = []
    for ts, row in df.iterrows():
        ts = pd.Timestamp(ts)
        out.append([ts.strftime("%Y-%m-%d"), int(ts.hour), num(row.get("EPS Estimate")), num(row.get("Reported EPS")), num(row.get("Surprise(%)"))])
    return out


def earn_session(t):
    """Before open / After close, from when the company reported in the past (Yahoo times)."""
    try:
        h = cached(("erndates", t), 6 * 3600, lambda: earn_rows(t), disk=True, swr=3 * 86400)
    except Exception:
        h = []
    hours = [r[1] for r in (h or []) if r and len(r) > 1 and r[1] is not None][:6]
    if not hours:
        return "Time TBA"
    late = sum(1 for x in hours if x >= 13)
    return "After close" if late * 2 >= len(hours) else "Before open"


BIG_EARN = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "BRK-B", "JPM", "LLY", "V", "WMT", "XOM", "UNH", "MA", "COST", "NFLX", "ORCL", "JNJ"]


# our name for a report: (short name for a small space, what it is in one or two plain sentences)
EV_INFO = {
    "CPI inflation": ("CPI inflation", "How fast prices are rising. Hotter than expected usually hits stocks."),
    "PCE inflation and spending": ("PCE inflation", "The inflation number the Fed itself watches, plus how much people spent."),
    "Jobs report (payrolls, unemployment)": ("Jobs report", "How many jobs were added last month, and the unemployment rate."),
    "GDP": ("GDP", "How fast the whole economy is growing."),
    "Fed interest rate decision": ("Fed decision", "The Fed raises, cuts or holds interest rates. The press conference starts at 2:30 PM."),
    "PPI inflation": ("PPI inflation", "What companies get paid for their goods. An early hint for consumer prices."),
    "Retail sales": ("Retail sales", "How much people spent in stores and online last month."),
    "Job openings (JOLTS)": ("Job openings", "How many jobs are open. Fewer means companies are slowing down hiring."),
    "Weekly jobless claims": ("Jobless claims", "How many people filed for unemployment for the first time last week."),
    "Industrial production": ("Factory output", "How much factories, mines and power plants made last month."),
    "Housing starts": ("Housing starts", "How many new homes builders began last month."),
    "Consumer sentiment (Michigan)": ("Consumer mood", "A survey of how people feel about their money and about prices."),
    "Employment cost index": ("Pay growth", "How fast pay is rising. Fast pay growth can keep inflation high."),
}


def econ_last():
    """The latest reading of each report on the calendar, in words. From FRED, so only with a key. One series that fails leaves the others."""
    if not fred_key():
        return {}

    def load():
        from concurrent.futures import ThreadPoolExecutor

        def get(x):
            try:
                return x, dict(fred(x))
            except Exception:
                return x, {}
        with ThreadPoolExecutor(4) as ex:
            D = dict(ex.map(get, ["CPIAUCNS", "PCEPILFE", "UNRATE", "PAYEMS", "A191RL1Q225SBEA", "ICSA", "PPIFID", "JTSJOL", "RSAFS", "INDPRO", "HOUST"]))
        out = {}
        day = dt.date.fromisoformat
        mon = lambda d_: f"{day(d_):%B}"
        back = lambda d_, m_: f"{day(d_).year - (1 if m_ == 12 or day(d_).month == 1 else 0)}-{(day(d_).month - (m_ % 12) - 1) % 12 + 1:02d}-01"
        for nm, ser, m_, words in (("CPI inflation", "CPIAUCNS", 12, "{v} over a year in {m}."),
                                   ("PCE inflation and spending", "PCEPILFE", 12, "{v} over a year in {m}, without food and energy."),
                                   ("PPI inflation", "PPIFID", 12, "{v} over a year in {m}."), ("Retail sales", "RSAFS", 1, "{s} in {m} from the month before."),
                                   ("Industrial production", "INDPRO", 1, "{s} in {m} from the month before.")):
            q = D.get(ser) or {}
            if q:
                d_ = max(q)
                b_ = q.get(back(d_, m_))  # the same month a year before (or the month before), never just "12 rows up": some months were never published
                if b_:
                    v = (q[d_] / b_ - 1) * 100
                    if m_ == 12 and v < 0:
                        words = "{s} over a year in {m}."
                    out[nm] = words.format(v=f"{v:.1f}%", s=f"{v:+.1f}%", m=mon(d_))
        jobs, un = D.get("PAYEMS") or {}, D.get("UNRATE") or {}
        if len(jobs) > 2:
            a_, b_ = sorted(jobs)[-2:]
            ch = (jobs[b_] - jobs[a_]) * 1000
            out["Jobs report (payrolls, unemployment)"] = f"{ch:+,.0f} jobs in {mon(b_)}" + (f", {un[max(un)]:.1f}% unemployment." if un else ".")
        g = D.get("A191RL1Q225SBEA") or {}
        if g:
            d_ = max(g)
            out["GDP"] = f"{g[d_]:+.1f}% a year in the {('first', 'second', 'third', 'fourth')[(day(d_).month - 1) // 3]} quarter."
        c_ = D.get("ICSA") or {}
        if c_:
            out["Weekly jobless claims"] = f"{c_[max(c_)]:,.0f} people in the week to {day(max(c_)):%b} {day(max(c_)).day}."
        o_ = D.get("JTSJOL") or {}
        if o_:
            out["Job openings (JOLTS)"] = f"{o_[max(o_)] / 1000:.1f} million open jobs in {mon(max(o_))}."
        h_ = D.get("HOUST") or {}
        if h_:
            out["Housing starts"] = f"A pace of {h_[max(h_)] / 1000:.2f} million homes a year in {mon(max(h_))}."
        return out
    return cached(("econlast",), 6 * 3600, load, disk=True, swr=5 * 86400)


def _saved(key):
    """True when any copy of a lookup is on this server already, however old."""
    return bool(S.CACHE.get(key)) or _hot_path(key).exists() or (DATA / "cache" / (hashlib.sha1(repr(key).encode()).hexdigest() + ".json")).exists()


def _saved_value(key):
    h = S.CACHE.get(key)
    if h:
        return h[1]
    try:
        return json.loads((DATA / "cache" / (hashlib.sha1(repr(key).encode()).hexdigest() + ".json")).read_text(encoding="utf-8"))["v"]
    except Exception:
        return None


def options_day(y, m):
    """Monthly options run out on the third Friday, or the trading day before when the market is closed then."""
    d = dt.date(y, m, 15)
    d += dt.timedelta(days=(4 - d.weekday()) % 7)
    while not _trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def cal_earnings(mine, today, end):
    """Earnings dates of your stocks, the biggest companies and the ones people open most (those only from what the server already has)."""
    names = mine + [n_ for n_ in BIG_EARN if n_ not in mine]
    if _fast_on():  # stocks nobody asked about yet come with the second answer, a moment later
        new = [n_ for n_ in names if not _saved(("earn", n_))]
        if new:
            _note_old()
            _bg(("calearn", tuple(new)), lambda: [earnings_date(n_) for n_ in new])
            names = [n_ for n_ in names if n_ not in new]

    def one(n_):
        d_ = earnings_date(n_)
        if not d_ or not today <= d_ <= end:
            return None
        if _fast_on() and not _saved(("erndates", n_)):
            _note_old()
            return n_, d_, ""
        return n_, d_, earn_session(n_)
    got = [x for x in pmap(one, names) if x]

    def others():
        out = []
        for n_ in night_list(260):
            d_ = _saved_value(("earn", n_))
            if d_ and _saved(("erndates", n_)):
                out.append([n_, d_])
        return out
    have = set(names)
    try:
        for n_, d_ in cached(("calothers",), 1800, others, swr=86400):
            if n_ not in have and today <= d_ <= end:
                got.append((n_, d_, earn_session(n_)))
    except Exception as e:
        loop_log("calendar earnings", e)
    return got


def cal_events(days=60):
    """Everything on the calendar for the next `days` days, Eastern time, and what could not be loaded. One event:
    d day, tm time, ts the same as a clock (None for "before open"), w name, s short name, k kind, i 3 high to 1 low, me yours, t ticker, go page, x what it is, lt last reading."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("America/New_York")
    day0 = et_now().date()
    end_ = day0 + dt.timedelta(days=days)
    today, end = day0.isoformat(), end_.isoformat()
    ev, missing = [], []
    try:
        last = soon(("econlast2",), 6 * 3600, econ_last, wait=0.8, swr=5 * 86400) or {}
    except Exception:
        last = {}

    def add(d, tm, w, k, i, go, **kw):
        if not today <= d <= end:
            return
        ts = None
        m_ = re.fullmatch(r"(\d{1,2}):(\d{2}) ([AP])M", tm or "")
        if m_:
            h_ = int(m_.group(1)) % 12 + (12 if m_.group(3) == "P" else 0)
            ts = int(dt.datetime.combine(dt.date.fromisoformat(d), dt.time(h_, int(m_.group(2))), tzinfo=tz).timestamp())
        sh, x = EV_INFO.get(w, (w, ""))
        e = {"d": d, "tm": tm, "ts": ts, "w": w, "s": sh, "k": k, "i": i, "go": go, "x": x, "lt": last.get(w, "")}
        e.update(kw)
        ev.append({a_: b_ for a_, b_ in e.items() if b_ not in ("", None)})
    mine = [n_ for n_ in dict.fromkeys(port_tickers() + wl_all()) if not any(ch in n_ for ch in "^=") and not n_.endswith("-USD")][:40]
    for n_, d_, tm in cal_earnings(mine, today, end):
        nm = NICE.get(n_) or _heat_name(n_) or ""
        add(d_, tm, f"{n_} earnings", "Earnings", 2, f"{n_} ERN", s=n_, t=n_, n=nm, me=1 if n_ in mine else None,
            x={"Before open": "Reports before the market opens.", "After close": "Reports after the market closes."}.get(tm, "Reports that day, time not set yet."))
    try:
        for d_ in fomc_dates():
            add(d_, "2:00 PM", "Fed interest rate decision", "Fed", 3, "FED")
    except Exception:
        missing.append("Fed meetings")
    ed = None
    try:
        ed = econ_dates()
    except Exception:
        missing.append("economic release dates")
    have = {(r_[0], r_[1]) for r_ in (ed or [])}
    ed = (ed or []) + [r_ for r_ in bls_official() if (r_[0], r_[1]) not in have]  # FRED lacks BLS dates until BLS loads them
    if not any(today <= r_[0] <= end for r_ in ed):
        try:
            ed = [[d_, w_, "Medium"] for d_, w_ in bls_dates()]
        except Exception:
            pass  # the BLS schedule blocks most servers; show it only when it loads
    for d_, w_, imp in ed:
        add(d_, ECON_TIME.get(w_, "8:30 AM"), w_, "Data", {"High": 3, "Medium": 2}.get(imp, 1), "ECO")
    try:
        up = next((b for b in auc()["blocks"] if b.get("title") == "Coming up"), None)
        for r in (up or {}).get("rows", []):
            m_ = re.match(r"(\d+)-Year(?: (\d+)-Month)?", str(r["term"]))
            if r["type"] in ("Note", "Bond", "TIPS") and m_:
                yr = int(m_.group(1)) + (1 if m_.group(2) else 0)  # "9-Year 10-Month" is the 10-year note sold a second time
                add(r["date"], "1:00 PM", f"{yr}-year {'inflation-protected ' if r['type'] == 'TIPS' else ''}Treasury auction", "Auction", 2 if yr in (10, 20, 30) and r["type"] != "TIPS" else 1, "AUC",
                    s=f"{yr}-year auction", y=yr, x=f"The government borrows money for {yr} years. Weak demand can push interest rates up.")
    except Exception:
        missing.append("Treasury auctions")
    for h_ in sorted(PAPER_HOLIDAYS):
        add(h_, "", f"Market closed, {_holiday_name(dt.date.fromisoformat(h_))}", "Closed", 2, "", s=_holiday_name(dt.date.fromisoformat(h_)).replace("Martin Luther King Jr. Day", "MLK Day"),
            x="No stock trading this day.")
    for h_ in sorted(PAPER_EARLY):
        add(h_, "1:00 PM", "Market closes early", "Early", 2, "", s="Closes 1 PM", x="Stock trading stops at 1:00 PM Eastern.")
    y, m = day0.year, day0.month
    while dt.date(y, m, 1) <= end_:
        big = m % 3 == 0
        add(options_day(y, m).isoformat(), "4:00 PM", "Big options expiration day" if big else "Monthly options expire", "Options", 2 if big else 1, "", s="Big options day" if big else "Options expire",
            x="Index futures and monthly index options end at the 9:30 open, stock options at 4:00 PM. Often the busiest day of the quarter." if big
            else "The month's stock options end at 4:00 PM, monthly index options at the 9:30 open. Trading is often heavier into the close.")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    hm = lambda e: (e.get("ts") or {"Before open": 1, "After close": 9e12}.get(e.get("tm"), 5e12 if e["k"] == "Earnings" else 0))
    ev.sort(key=lambda e: (e["d"], hm(e), -e["i"], e["w"]))
    return ev, missing, today


@fn("cal", "Calendar: earnings for your stocks, Fed meetings, data releases, auctions", "CAL", ticker=False, group="Portfolio")
def cal(t="", a="", show="", **kw):
    opts = ["Everything", "High impact + your earnings", "All earnings", "My earnings", "Economy"]
    show = show if show in opts else "Everything"
    ev, missing, today = cal_events()
    keep = {"Everything": lambda e: e["k"] not in ("Closed", "Early", "Options"), "High impact + your earnings": lambda e: e["i"] == 3 or e.get("me"), "All earnings": lambda e: e["k"] == "Earnings",
            "My earnings": lambda e: e.get("me"), "Economy": lambda e: e["k"] in ("Fed", "Data", "Auction")}[show]
    rows = []
    for e in ev:
        if not keep(e):
            continue
        d_, away = dt.date.fromisoformat(e["d"]), (dt.date.fromisoformat(e["d"]) - dt.date.fromisoformat(today)).days
        rows.append({"date": e["d"], "what": e["w"], "kind": e["k"], "imp": "Your stock" if e.get("me") else {3: "High", 2: "Medium"}.get(e["i"], "Low"), "time": e.get("tm", ""),
                     "day": f"{d_:%a}", "in": "today" if not away else f"{away}d", "go": {"Earnings": f"open|{e['go']}", "Fed": "rate path|FED", "Auction": "auctions|AUC"}.get(e["k"], "economy|ECO"),
                     **({"_cls": "hi"} if e["i"] == 3 else {})})
    notes = ["Next 60 days, US Eastern time. Red moves the whole market, orange can, yellow rarely does. "
             "Earnings: the biggest US companies, the stocks members open most, and your own."]
    if show not in ("My earnings", "All earnings") and not fred_key():
        notes.append("GDP, PCE, retail sales and other dates switch on once the site owner adds a free FRED key. CPI, jobs, PPI and JOLTS dates come from the BLS schedule.")
    if missing:
        notes.append("Could not load right now: " + ", ".join(missing) + ".")
    return {"title": "CAL", "sub": "calendar", "ev": ev, "today": today, "missing": missing,
            "tabs": [{"param": "show", "options": opts, "current": show}], "notes": notes, "next": ["WL", "PORT", "FED"],
            "blocks": [table(rows, [("date", "Date", "date"), ("what", "Event", "text"), ("imp", "Impact", "impact"), ("time", "Time ET", "text"), ("day", "", "text"),
                                    ("in", "In", "text"), ("go", "", "cmdbtn")])
                       if rows else {"type": "text", "text": "Nothing scheduled in the next 60 days for this view."}],
            "source": "Earnings dates: Yahoo Finance (can shift, confirm with the company). Fed meetings: federalreserve.gov. Auctions: U.S. Treasury. Market holidays: NYSE. "
                      "Economic release dates and last readings: BLS published schedule and FRED, Federal Reserve Bank of St. Louis. This product uses the FRED API but is not endorsed or certified by the "
                      "Federal Reserve Bank of St. Louis."}


# ------------------------------------------------------------------ ERN: earnings reactions and the move options are pricing
def _naive_index(df):
    df = df.copy()
    idx = pd.to_datetime(df.index)
    try:
        idx = idx.tz_localize(None)
    except Exception:
        pass
    df.index = idx.normalize()
    return df


def earn_move(t, day, late):
    """What options price for the report itself, in % up or down on average, and a sentence about it.
    The first expiry after the report also holds every ordinary day until then. What such a day costs comes from the last expiry before the report,
    and is taken off. Without an expiry before it the two cannot be told apart, so there is a sentence but no number."""
    now = et_now()
    exps = [e for e in cached(("exps", t), 3600, lambda: list(yft(t).options or [])) if opt_close(e) > now]
    after = next((e for e in exps if (e > day if late else e >= day)), None)
    before = next((e for e in reversed(exps) if (e <= day if late else e < day)), None)
    if not after:
        return None, "The next earnings date is too far out for listed options to price it yet." if exps else ""
    ch = opt_load(t)
    spot, have = ch["spot"], {r[0] for r in ch["rows"]}
    rows = ch["rows"] + [r for e in (after, before) if e and e not in have for r in cached(("optexp", t, e), 900, lambda e=e: opt_rows(t, e))[0]]
    n1, sd1 = opt_sessions(dt.date.fromisoformat(after), now), opt_sd(rows, spot, after)
    if not sd1:
        return None, ""
    n0 = opt_sessions(dt.date.fromisoformat(before), now) if before else 0
    sd0 = opt_sd(rows, spot, before) if n0 >= 0.25 else None
    if not sd0:
        return None, (f"Options that expire {day_text(after)} price a move of about \u00b1{sd1 * 0.8 / spot * 100:.1f}% until then, the report and the days around it together."
                      if n1 <= 3 else f"No options expire shortly before the report, so its share of the price is not known yet. The first ones after it expire {day_text(after)}.")
    v = math.sqrt(max(0.0, sd1 ** 2 - sd0 ** 2 / n0 * max(0.0, n1 - 1))) * 0.8 / spot * 100   # 0.8: from two times in three to the average size
    if v < 0.05:
        return None, "Options do not price anything extra for the report yet."
    return v, f"Options price about \u00b1{v:.1f}% for the report itself (from the ones that expire {day_text(after)}, less the ordinary days before)."


@fn("ern", "Earnings: past earnings-day moves, beats and misses, and the move options are pricing", "AAPL ERN")
def ern(t="", a="", **kw):
    t = T(t)

    try:
        ed = cached(("erndates", t), 6 * 3600, lambda: earn_rows(t), disk=True, swr=3 * 86400)
    except Exception:
        ed = []
    if not ed:
        raise ValueError(f"No earnings history came back for {t}. It may be an ETF or index, or Yahoo is not answering right now.")
    px = _naive_index(daily(t, 5)[0])["close"].dropna()
    today = dt.date.today().isoformat()
    rows, nxt, nx = [], None, None
    for d_, hour, est, act, sur in sorted(ed):
        if d_ >= today and act is None:
            nxt = nxt or d_
            nx = nx or {"date": d_, "est": est, "when": "after close" if hour >= 16 else "before open" if 0 < hour < 12 else ""}
            continue
        day = pd.Timestamp(d_)
        after = px.index.searchsorted(day, side="right" if hour >= 16 else "left")   # after the close reacts next day, before the open reacts same day
        if after <= 0 or after >= len(px):
            continue
        move = (px.iloc[after] / px.iloc[after - 1] - 1) * 100
        rows.append({"date": d_, "when": "after close" if hour >= 16 else "before open", "est": est, "act": act, "sur": sur, "move": float(move),
                     "res": "Beat" if (sur or 0) > 0 else "Miss" if (sur or 0) < 0 else ""})
    rows = sorted(rows, key=lambda r: r["date"], reverse=True)[:12]
    moves = [r["move"] for r in rows]
    implied, note_imp = None, ""
    if nxt:
        try:
            implied, note_imp = earn_move(t, nxt, bool(nx and nx["when"] == "after close"))
        except Exception as e:
            loop_log(f"earnings move {t}", e)
    beats = [r for r in rows if r["res"]]
    k = [kpi("Next earnings", nxt, "date"), kpi("Options price for the report \u00b1", implied, "pct1"), kpi("Average past move", float(np.mean(np.abs(moves))) if moves else None, "pct1"),
         kpi("Biggest past move", max(moves, key=abs) if moves else None, "spct1"), kpi("Last reaction", moves[0] if moves else None, "spct1"),
         kpi("Beat rate", len([r for r in beats if r["res"] == "Beat"]) / len(beats) * 100 if beats else None, "pct1")]
    cr = rows[::-1]
    c = chart([{"type": "bar", "x": [r["date"] for r in cr], "y": [r["move"] for r in cr], "marker": {"color": [UP if r["move"] >= 0 else DN for r in cr]}, "name": "Move %"}],
              {"yaxis": {"ticksuffix": "%"}, "xaxis": {"type": "category"}}, 260, "Stock move on each earnings day")
    notes = [note_imp] if note_imp else []
    if implied is not None and moves:
        avg = float(np.mean(np.abs(moves)))
        notes.append(f"Past reports moved the stock {avg:.1f}% on average, so options are pricing {'about the same as' if abs(implied / avg - 1) < 0.1 else 'more than' if implied > avg else 'less than'} usual.")
    return {"title": f"{t} ERN", "sub": "earnings", "ctx": t, "nx": nx, "imp": implied, "imp_text": note_imp, "kpis": k, "kpis_after": True, "notes": notes, "next": [f"{t} EE", f"{t} OMON"],
            "blocks": [c, table(rows, [("date", "Report date", "date"), ("when", "Timing", "text"), ("est", "Expected EPS", "num2"), ("act", "Actual EPS", "num2"), ("sur", "Surprise %", "spct1"),
                                       ("res", "", "text"), ("move", "Stock move", "spct1")])],
            "source": "Earnings dates and EPS: Yahoo Finance via yfinance. Moves: close before the report to the first close after. What options price for the report: the call plus put price of the first expiry after it, less the ordinary days, which come from the last expiry before it."}


# ------------------------------------------------------------------ VOL: implied vs realized volatility, term structure, skew
@fn("vol", "Volatility: what options imply vs how much the stock really moves", "AAPL VOL")
def vol(t="", a="", **kw):
    t0 = T(t)
    t = OPT_ALIAS.get(t0, t0)
    ahead(("chain", t), lambda: opt_load(t))
    px = _naive_index(daily(t, 2)[0])["close"].dropna()
    lr = np.log(px / px.shift(1)).dropna()
    rv = lambda n_: float(lr.iloc[-n_:].std() * math.sqrt(252) * 100) if len(lr) >= n_ else None
    rv20s = (lr.rolling(20).std() * math.sqrt(252) * 100).dropna()
    last_y = rv20s.iloc[-252:]
    pctl = float((last_y < last_y.iloc[-1]).mean() * 100) if len(last_y) > 30 else None
    k = [kpi("Realized vol, 20 days", rv(20), "pct1"), kpi("Realized vol, 60 days", rv(60), "pct1"), kpi("Realized vol vs its past year", pctl, "num0")]
    blocks, notes = [], []
    try:
        chd = opt_load(t)
        ch, spot, mv = opt_live(chd["rows"]), chd["spot"], opt_move(chd)
        notes.append(opt_when(chd))
        term = []
        for e_ in sorted({r[0] for r in ch}):
            sub = [r for r in ch if r[0] == e_ and r[6] > 0.01]
            ks = sorted({r[3] for r in sub}, key=lambda k_: abs(k_ - spot))
            if not ks:
                continue
            ivs = [r[6] for r in sub if r[3] == ks[0]]
            if ivs:
                term.append({"exp": e_, "days": sub[0][1], "iv": float(np.mean(ivs)) * 100})
        if term:
            near = min(term, key=lambda x: abs(x["days"] - 30))
            sub = [r for r in ch if r[0] == near["exp"] and r[6] > 0.01]
            pick = lambda side, target: next(iter(sorted([r for r in sub if r[2] == side], key=lambda r: abs(r[3] - target))), None)
            pu, ca = pick("P", spot * 0.95), pick("C", spot * 1.05)
            skew = (pu[6] - ca[6]) * 100 if pu and ca else None
            r20 = rv(20)
            k = [kpi(f"Implied vol, ~{near['days']}d", near["iv"], "pct1"), kpi("Implied minus realized", near["iv"] - r20 if r20 else None, "snum1"), kpi("Skew (5% put minus 5% call)", skew, "snum1"),
                 kpi("Expected move, one day \u00b1", mv["pct"] if mv else None, "pct1")] + k
            if mv:
                notes.append(f"The expected move is for {day_text(mv['day'])}, from what the options that expire {day_text(mv['exp'])} cost: the price stays inside it about two days in three.")
            blocks.append(chart([{"type": "scatter", "mode": "lines+markers", "x": [x["exp"] for x in term], "y": [x["iv"] for x in term], "line": {"color": AMBER, "width": 2}, "name": "At-the-money IV"}],
                                {"yaxis": {"ticksuffix": "%"}, "xaxis": {"type": "category"}}, 240, "Implied volatility by expiry"))
            if r20:
                d = near["iv"] - r20
                notes.append(f"Options imply {near['iv']:.0f}% a year, the stock has been moving at {r20:.0f}%. Options look {'expensive' if d > 3 else 'cheap' if d < -3 else 'about fair'} against recent movement.")
            if skew is not None:
                notes.append(f"Skew of {skew:+.1f} points: " + ("downside protection costs more than upside bets, the usual pattern." if skew > 0.5 else "upside calls cost more than downside puts, which is unusual and often means people are chasing." if skew < -0.5 else "puts and calls cost about the same."))
    except Exception:
        notes.append("Option data did not load, so only realized volatility is shown.")
    blocks.append(chart([{"type": "scatter", "x": [d_.strftime("%Y-%m-%d") for d_ in rv20s.index[-252:]], "y": [float(v) for v in rv20s.iloc[-252:]], "line": {"color": WHITE, "width": 1.5}, "name": "Realized 20d"}],
                        {"yaxis": {"ticksuffix": "%"}}, 240, "Realized volatility (20-day), past year"))
    return fut_page(t0, t, {"title": f"{t} VOL", "sub": "volatility", "ctx": t, "kpis": k, "notes": notes, "next": [f"{t} GEX", f"{t} ERN"], "blocks": blocks,
            "source": "Realized: daily closes. Implied: Yahoo option chains, at-the-money, nearest expiries. A free source has no implied-vol history, so the percentile is on realized vol."})


# ------------------------------------------------------------------ SEAS: seasonality
@fn("seas", "Seasonality: which months and weekdays have been good or bad", "AAPL SEAS · NQ=F SEAS")
def seas(t="", a="", **kw):
    t = T(t)
    px = _naive_index(daily(t, 10)[0])["close"].dropna()
    if len(px) < 300:
        raise ValueError(f"Not enough price history for {t} to show seasonality.")
    m = px.resample("ME").last().pct_change().dropna() * 100
    nxt = px.index[-1].date() + dt.timedelta(days=1)
    while not t.endswith("-USD") and not _trading_day(nxt):
        nxt += dt.timedelta(days=1)
    if nxt.month == px.index[-1].month:
        m = m.iloc[:-1]  # this month is not over yet
    yrs = sorted({d_.year for d_ in m.index})
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    rows = []
    for i, n_ in enumerate(names, 1):
        v = m[m.index.month == i]
        if len(v):
            rows.append({"m": n_, "avg": float(v.mean()), "med": float(v.median()), "win": float((v > 0).mean() * 100), "best": float(v.max()), "worst": float(v.min()), "n": len(v),
                         "_cls": "total" if i == dt.date.today().month else ""})
    d = px.pct_change().dropna() * 100
    dow = [{"d": n_, "avg": float(d[d.index.dayofweek == i].mean()), "win": float((d[d.index.dayofweek == i] > 0).mean() * 100)} for i, n_ in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri"]) if (d.index.dayofweek == i).any()]
    cur = next((r for r in rows if r["_cls"]), None)
    best = max(rows, key=lambda r: r["avg"])
    worst = min(rows, key=lambda r: r["avg"])
    k = [kpi(f"{cur['m']} average" if cur else "This month", cur["avg"] if cur else None, "spct1"), kpi(f"{cur['m']} up years" if cur else "Up years", cur["win"] if cur else None, "pct1"),
         kpi(f"Best month: {best['m']}", best["avg"], "spct1"), kpi(f"Worst month: {worst['m']}", worst["avg"], "spct1"), kpi("Years of data", len(yrs), "num0")]
    c1 = chart([{"type": "bar", "x": [r["m"] for r in rows], "y": [r["avg"] for r in rows], "marker": {"color": [UP if r["avg"] >= 0 else DN for r in rows]}}], {"yaxis": {"ticksuffix": "%"}}, 260, "Average return by month")
    c2 = chart([{"type": "bar", "x": [r["d"] for r in dow], "y": [r["avg"] for r in dow], "marker": {"color": [UP if r["avg"] >= 0 else DN for r in dow]}}], {"yaxis": {"ticksuffix": "%"}}, 260, "Average return by weekday")
    return {"title": f"{t} SEAS", "sub": "seasonality", "ctx": t, "kpis": k, "kpis_after": True,
            "notes": [f"Based on {len(yrs)} years. Past patterns are weak evidence: a month that was up 7 years out of 10 can easily be down this year."],
            "blocks": [grid(c1, c2), table(rows, [("m", "Month", "text"), ("avg", "Average", "spct1"), ("med", "Median", "spct1"), ("win", "Up years %", "num0"), ("best", "Best", "spct1"), ("worst", "Worst", "spct1"), ("n", "Years", "num0")])],
            "source": "Daily closes via yfinance, month-end to month-end moves of the price, without dividends."}


# ------------------------------------------------------------------ CORR: correlation grid
@fn("corr", "Correlation: which of your holdings move together", "CORR · AAPL MSFT NVDA SPY CORR [3M 6M 1Y 2Y]", ticker=False, group="Markets")
def corr(t="", a="", period="", tickers="", **kw):
    toks = [x for x in ([t] if t else []) + args(a) + args(tickers) if x]
    per = next((x for x in toks if x in ("3M", "6M", "1Y", "2Y")), None) or (period if period in ("3M", "6M", "1Y", "2Y") else "1Y")
    names = [OPT_ALIAS.get(x, x) if x in ("SPX", "NDX") else x for x in toks if x not in ("3M", "6M", "1Y", "2Y")]
    auto = len(names) < 2
    if auto:
        names = list(dict.fromkeys(names + port_tickers()[:8] + ["SPY", "QQQ", "TLT", "GLD"]))
    names = list(dict.fromkeys(names))[:14]
    px = closes(names, {"3M": "3mo", "6M": "6mo", "1Y": "1y", "2Y": "2y"}[per])
    names = [n_ for n_ in names if n_ in px.columns and px[n_].dropna().shape[0] > 20]
    if len(names) < 2:
        raise ValueError("Need at least two tickers with price history. Example: AAPL MSFT NVDA SPY CORR")
    cm = px[names].pct_change().dropna(how="all").corr()
    z = [[None if pd.isna(cm.loc[r_, c_]) else round(float(cm.loc[r_, c_]), 2) for c_ in names] for r_ in names]
    hm = chart([{"type": "heatmap", "x": names, "y": names, "z": z, "zmin": -1, "zmax": 1, "colorscale": [[0, DN], [0.5, "#222226"], [1, UP]], "text": z, "texttemplate": "%{text}", "showscale": False}],
               {"yaxis": {"autorange": "reversed"}, "margin": {"l": 70, "b": 50}}, max(260, 34 * len(names) + 80), "1.00 = move together, 0 = unrelated, negative = move opposite")
    pairs = sorted([{"a": names[i], "b": names[j], "c": z[i][j]} for i in range(len(names)) for j in range(i + 1, len(names)) if z[i][j] is not None], key=lambda r: r["c"])
    low, high = pairs[:5], pairs[-5:][::-1]
    return {"title": "CORR", "sub": f"correlation, {per}", "tabs": [{"param": "period", "options": ["3M", "6M", "1Y", "2Y"], "current": per}], "params": {"tickers": " ".join(names)},
            "notes": (["Showing your portfolio plus SPY, QQQ, TLT and GLD. Type your own list in the box."] if auto else []) + ["Holdings that all sit near 1.00 are really one bet. Diversification comes from the low numbers."],
            "blocks": [form("{tickers} CORR", [("tickers", "Tickers, separated by spaces", " ".join(names))], "Compare"), hm,
                       grid(table(high, [("a", "", "cmd"), ("b", "", "cmd"), ("c", "Correlation", "num2")], title="Move together the most"),
                            table(low, [("a", "", "cmd"), ("b", "", "cmd"), ("c", "Correlation", "num2")], title="Move together the least"))],
            "source": "Daily returns via yfinance."}


# ------------------------------------------------------------------ RISK: futures position size
FUT_SPECS = {"NQ": ("E-mini Nasdaq 100", 20, 0.25), "MNQ": ("Micro Nasdaq 100", 2, 0.25), "ES": ("E-mini S&P 500", 50, 0.25), "MES": ("Micro S&P 500", 5, 0.25),
             "YM": ("E-mini Dow", 5, 1), "MYM": ("Micro Dow", 0.5, 1), "RTY": ("E-mini Russell 2000", 50, 0.1), "M2K": ("Micro Russell 2000", 5, 0.1),
             "CL": ("Crude oil", 1000, 0.01), "MCL": ("Micro crude oil", 100, 0.01), "NG": ("Natural gas", 10000, 0.001), "GC": ("Gold", 100, 0.1), "MGC": ("Micro gold", 10, 0.1),
             "SI": ("Silver", 5000, 0.005), "SIL": ("Micro silver", 1000, 0.005), "HG": ("Copper", 25000, 0.0005), "ZN": ("10-year Treasury note", 1000, 1 / 64),
             "ZB": ("30-year Treasury bond", 1000, 1 / 32), "6E": ("Euro", 125000, 0.00005)}
FUT_MICRO = {"NQ": "MNQ", "ES": "MES", "YM": "MYM", "RTY": "M2K", "CL": "MCL", "GC": "MGC", "SI": "SIL"}
FUT_INDEX = ("NQ", "MNQ", "ES", "MES", "YM", "MYM", "RTY", "M2K")


ROT_ETFS = [("XLK", "Technology"), ("XLC", "Communication"), ("XLY", "Consumer discretionary"), ("XLF", "Financials"), ("XLI", "Industrials"),
            ("XLB", "Materials"), ("XLE", "Energy"), ("XLV", "Health care"), ("XLP", "Consumer staples"), ("XLU", "Utilities"), ("XLRE", "Real estate")]


@fn("rot", "Sector rotation: which sectors are leading or lagging the S&P 500, and which way they are turning", "ROT", ticker=False, group="Markets")
def rot(t="", a="", **kw):
    spy = _naive_index(daily("SPY", 2)[0])["close"].dropna()
    win = {"1W": 5, "1M": 21, "3M": 63, "6M": 126}
    rows, pts = [], []
    ytd0 = spy[spy.index.year == spy.index[-1].year]
    for tk, nm in ROT_ETFS:
        try:
            px = _naive_index(daily(tk, 2)[0])["close"].dropna().reindex(spy.index).ffill().dropna()
        except Exception:
            continue
        if len(px) < 130:
            continue
        rel = px / spy.reindex(px.index)
        def ch(n, s=px):
            return (float(s.iloc[-1]) / float(s.iloc[-1 - n]) - 1) * 100
        yt = px[px.index.year == px.index[-1].year]
        ytd = (float(yt.iloc[-1]) / float(px[px.index < yt.index[0]].iloc[-1]) - 1) * 100 if len(px[px.index < yt.index[0]]) else None
        rs = ch(63, rel)   # 3-month relative strength vs SPY
        mom = ch(21, rel)  # 1-month change in relative strength
        if rs >= 0 and mom >= 0:
            phase = "Leading"
        elif rs >= 0:
            phase = "Weakening"
        elif mom >= 0:
            phase = "Improving"
        else:
            phase = "Lagging"
        rows.append({"s": f"{nm}|{tk} GP 6M VS SPY", "w": ch(5), "m": ch(21), "q": ch(63), "h": ch(126), "y": ytd, "rs": rs, "ph": phase})
        pts.append((tk, nm, rs, mom, phase))
    if not rows:
        raise ValueError("Sector prices did not come back. Try again in a minute.")
    rows.sort(key=lambda r: -r["rs"])
    sc = lambda n: (float(spy.iloc[-1]) / float(spy.iloc[-1 - n]) - 1) * 100
    spy_row = {"s": "S&P 500|SPY GP 6M", "w": sc(5), "m": sc(21), "q": sc(63), "h": sc(126),
               "y": (float(ytd0.iloc[-1]) / float(spy[spy.index < ytd0.index[0]].iloc[-1]) - 1) * 100 if len(spy[spy.index < ytd0.index[0]]) else None, "rs": 0.0, "ph": "Benchmark"}
    col = {"Leading": UP, "Weakening": AMBER, "Improving": "#7fb3ff", "Lagging": DN}
    traces = [{"type": "scatter", "mode": "markers+text", "x": [p[2] for p in pts], "y": [p[3] for p in pts], "text": [p[0] for p in pts],
               "textposition": "top center", "marker": {"size": 12, "color": [col[p[4]] for p in pts]},
               "hovertext": [f"{p[1]}: {p[4]}" for p in pts], "hoverinfo": "text", "showlegend": False}]
    lay = {"xaxis": {"title": "3-month strength vs S&P 500 (%)", "zeroline": True, "zerolinecolor": "#555"},
           "yaxis": {"title": "Last month's change in strength (%)", "zeroline": True, "zerolinecolor": "#555"},
           "annotations": [{"xref": "paper", "yref": "paper", "x": xx, "y": yy, "text": tx, "showarrow": False, "font": {"color": "#777", "size": 11}}
                           for xx, yy, tx in ((0.98, 0.98, "Leading"), (0.02, 0.98, "Improving"), (0.02, 0.02, "Lagging"), (0.98, 0.02, "Weakening"))]}
    lead = [p[1] for p in pts if p[4] == "Leading"]
    impr = [p[1] for p in pts if p[4] == "Improving"]
    k = [kpi("Leading", len(lead), "num0"), kpi("Improving", len(impr), "num0"), kpi("Weakening", sum(p[4] == "Weakening" for p in pts), "num0"),
         kpi("Lagging", sum(p[4] == "Lagging" for p in pts), "num0")]
    notes = ["Each sector ETF is measured against the S&P 500 (SPY). Right of center: it has beaten the market over 3 months. Above center: that lead grew (or the gap shrank) in the last month.",
             "Sectors tend to move clockwise: Improving, then Leading, then Weakening, then Lagging. It is a tendency, not a rule."]
    if impr:
        notes.insert(0, f"Turning up: {', '.join(impr)}.")
    return {"title": "Sector rotation", "sub": "11 S&P 500 sectors vs the index", "kpis": k, "notes": notes,
            "blocks": [chart(traces, lay, 460, "Where each sector sits"),
                       table(rows + [spy_row], [("s", "Sector", "cmdbtn"), ("w", "1 week", "spct1"), ("m", "1 month", "spct1"), ("q", "3 months", "spct1"), ("h", "6 months", "spct1"),
                                                ("y", "Year to date", "spct1"), ("rs", "3M vs S&P", "spct1"), ("ph", "Phase", "text")], "Returns (click a sector to chart it against SPY)")],
            "source": "Sector SPDR ETFs via yfinance, daily closes, without dividends"}


# ------------------------------------------------------------------ IBUY: market-wide insider buying (SEC Form 4, built up in the background)
INS_DB = DATA / "insiders.sqlite"
_INS = {"busy": False, "last": 0.0}


def _ins_conn():
    import sqlite3
    INS_DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(INS_DB, timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS seen (acc TEXT PRIMARY KEY, filed TEXT)")
    c.execute("""CREATE TABLE IF NOT EXISTS trades (acc TEXT, filed TEXT, tdate TEXT, ticker TEXT, issuer TEXT, cik INTEGER, owner TEXT, role TEXT,
                 code TEXT, shares REAL, price REAL, value REAL, after REAL, PRIMARY KEY (acc, tdate, shares, price, code))""")
    c.execute("CREATE INDEX IF NOT EXISTS t_date ON trades (tdate)")
    if "amend" not in {r[1] for r in c.execute("PRAGMA table_info(trades)")}:
        try:
            c.execute("ALTER TABLE trades ADD COLUMN amend INTEGER DEFAULT 0")  # 1 = from a corrected form (4/A)
        except sqlite3.OperationalError:
            pass  # another process was faster
    return c


def sec_text(url, timeout=45):
    ua = {"User-Agent": rt_config.edgar_identity(), "Accept-Encoding": "gzip, deflate"}
    _sec_turn()
    r = requests.get(url, headers=ua, timeout=timeout)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.text


def parse_form4(txt):
    """Open-market purchases (P) and sales (S) from a Form 4 submission. Returns a list of dicts."""
    import re
    import xml.etree.ElementTree as ET
    m = re.search(r"<ownershipDocument>.*?</ownershipDocument>", txt or "", re.S)
    if not m:
        return []
    try:
        root = ET.fromstring(m.group(0))
    except Exception:
        return []
    g = lambda el, path: (el.findtext(path) or "").strip() if el is not None else ""
    iss = root.find("issuer")
    ticker = g(iss, "issuerTradingSymbol").upper()
    amend = int(g(root, "documentType").upper() == "4/A")
    out_owner, roles = [], []
    for ow in root.findall("reportingOwner"):
        out_owner.append(g(ow, "reportingOwnerId/rptOwnerName"))
        rel = ow.find("reportingOwnerRelationship")
        if g(rel, "officerTitle"):
            roles.append(g(rel, "officerTitle"))
        elif g(rel, "isDirector") in ("1", "true"):
            roles.append("Director")
        elif g(rel, "isTenPercentOwner") in ("1", "true"):
            roles.append("10% owner")
        elif g(rel, "isOfficer") in ("1", "true"):
            roles.append("Officer")
    out = []
    for tr in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = g(tr, "transactionCoding/transactionCode")
        if code not in ("P", "S"):
            continue
        sh = num(g(tr, "transactionAmounts/transactionShares/value"))
        px = num(g(tr, "transactionAmounts/transactionPricePerShare/value"))
        if not sh or not px:
            continue
        out.append({"tdate": g(tr, "transactionDate/value")[:10], "ticker": ticker, "issuer": g(iss, "issuerName"), "cik": int(num(g(iss, "issuerCik")) or 0),
                    "owner": " / ".join(x for x in out_owner if x)[:120], "role": ", ".join(dict.fromkeys(roles))[:80] or "Insider",
                    "amend": amend, "code": code, "shares": sh, "price": px, "value": sh * px, "after": num(g(tr, "postTransactionAmounts/sharesOwnedFollowingTransaction/value"))})
    return out


def ins_day_index(day):
    """Form 4 filings listed in the SEC daily index for one day: [(accession, path)]. The list of a day comes out late in the evening and never on a
    holiday, so a missing one is asked for again for three days."""
    q = (day.month - 1) // 3 + 1
    refused = False
    try:
        txt = sec_text(f"https://www.sec.gov/Archives/edgar/daily-index/{day.year}/QTR{q}/form.{day:%Y%m%d}.idx")
    except requests.HTTPError as e:
        refused = getattr(e.response, "status_code", 0) == 403  # no such list, or no more answers for now
        if not refused:
            raise
        txt = None
    if not txt:
        raise Half([], 3600 if refused or day > dt.date.today() - dt.timedelta(days=4) else None)
    out = {}
    for line in txt.splitlines():
        if not (line.startswith("4 ") or line.startswith("4/A ")):
            continue
        path = line.split()[-1]
        if path.endswith(".txt"):
            out[path.rsplit("/", 1)[-1][:-4]] = path
    return list(out.items())


def ins_twin(c, acc, x):
    """The same trade in another filing: a corrected form (4/A) repeats what the first one said, with the shares or the price put right.
    Returns the row id of the one it replaces (for a correction) or that replaces it (for a first form that is read later)."""
    L = c.execute("SELECT rowid, shares, price FROM trades WHERE owner=? AND ticker=? AND tdate=? AND code=? AND acc!=? AND amend=?",
                  (x["owner"], x["ticker"], x["tdate"], x["code"], acc, 0 if x["amend"] else 1)).fetchall()
    near = sorted((r for r in L if r[1] == x["shares"] or r[2] == x["price"]), key=lambda r: (r[1] != x["shares"]) + (r[2] != x["price"]))
    return (near or L[:1] if len(L) == 1 else near[:1] or [[None]])[0][0]


def ins_update(budget=90, days=10):
    """Read new Form 4 filings for the last few days, within a time budget. Called every few minutes in the background."""
    if not has_identity():
        return 0
    t0, added = time.time(), 0
    c = _ins_conn()
    seen = {r[0] for r in c.execute("SELECT acc FROM seen")}
    today = dt.date.today()
    for back in range(days):
        day = today - dt.timedelta(days=back)
        if day.weekday() >= 5:
            continue
        try:
            # two names: what was read on the day itself may have been early, so it does not count for the days after
            items = cached(("f4idx2", day.isoformat(), "today" if back == 0 else "after"), 1800 if back == 0 else 86400 * 7, lambda d=day: ins_day_index(d))
        except Exception as e:
            loop_log("insiders index", e)
            continue
        for acc, path in items:
            if acc in seen:
                continue
            if time.time() - t0 > budget:
                c.close()
                return added
            try:
                txt = sec_text("https://www.sec.gov/Archives/" + path)
                time.sleep(0.2)  # leave room for visitors' SEC requests
            except Exception as e:
                loop_log("insiders filing", e)
                continue
            for x in parse_form4(txt):
                twin = ins_twin(c, acc, x)
                if twin and not x["amend"]:
                    continue
                if twin:
                    c.execute("DELETE FROM trades WHERE rowid=?", (twin,))
                c.execute("INSERT OR IGNORE INTO trades (acc,filed,tdate,ticker,issuer,cik,owner,role,code,shares,price,value,after,amend) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (acc, day.isoformat(), x["tdate"], x["ticker"], x["issuer"], x["cik"], x["owner"], x["role"], x["code"], x["shares"], x["price"], x["value"], x["after"], x["amend"]))
                added += 1
            c.execute("INSERT OR IGNORE INTO seen VALUES (?, ?)", (acc, day.isoformat()))
            seen.add(acc)
            c.commit()
    old = (today - dt.timedelta(days=200)).isoformat()
    c.execute("DELETE FROM trades WHERE filed < ?", (old,))
    c.execute("DELETE FROM seen WHERE filed < ?", (old,))
    c.commit()
    c.close()
    return added


def ins_maybe_run():
    if _INS["busy"] or time.time() - _INS["last"] < 300 or not has_identity():
        return
    _INS["busy"], _INS["last"] = True, time.time()

    def go():
        try:
            ins_update()
        except Exception as e:
            loop_log("insiders", e)
        finally:
            _INS["busy"] = False
    threading.Thread(target=go, daemon=True).start()


IBUY_VIEWS = {"Buys, last 7 days": 7, "Biggest buys, 30 days": 30, "Cluster buys": 30, "CEO and CFO buys": 60, "Biggest sells, 7 days": 7}


@fn("ibuy", "Insider buying: every recent open-market purchase by company insiders, across the whole market (SEC Form 4)", "IBUY", ticker=False, group="Markets")
def ibuy(t="", a="", view="", **kw):
    if not has_identity():
        return sec_setup("IBUY", "insider buying")
    view = next((v for v in IBUY_VIEWS if v.lower() == (view or "").lower()), "Buys, last 7 days")
    days = IBUY_VIEWS[view]
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    if not INS_DB.exists():
        return {"title": "Insider buying", "notes": ["The terminal is still reading the latest insider filings. Check back in about 15 minutes."], "blocks": []}
    c = _ins_conn()
    code = "S" if "sells" in view else "P"
    rows = c.execute("SELECT DISTINCT tdate, ticker, issuer, owner, role, shares, price, value, after FROM trades WHERE code=? AND tdate>=? AND ticker!='' "
                     "AND UPPER(ticker) NOT IN ('NONE','N/A','NA','-') ORDER BY value DESC", (code, since)).fetchall()
    nseen, newest = c.execute("SELECT COUNT(*), MAX(filed) FROM seen").fetchone()
    c.close()
    cols = ["date", "t", "co", "who", "role", "shares", "price", "value", "after"]
    rs = [dict(zip(cols, r)) for r in rows]
    if view == "CEO and CFO buys":
        rs = [r for r in rs if re.search(r"\bC[EF]O\b|CHIEF EXECUTIVE|CHIEF FINANCIAL|(?<!VICE.)(?<!V\.P\. )\bPRESIDENT", (r["role"] or "").upper())]
    notes = []
    if view == "Cluster buys":
        by = {}
        for r in rs:
            by.setdefault(r["t"], []).append(r)
        rs = []
        for tk, lst in by.items():
            people = {r["who"] for r in lst}
            if len(people) >= 2:
                rs.append({"t": tk, "co": lst[0]["co"], "who": f"{len(people)} insiders", "role": ", ".join(sorted({r["role"] for r in lst}))[:60],
                           "value": sum(r["value"] for r in lst), "date": max(r["date"] for r in lst), "shares": sum(r["shares"] for r in lst), "price": None, "after": None})
        rs.sort(key=lambda r: -r["value"])
        notes.append("Two or more different insiders buying the same stock within 30 days. Research has long found cluster buying to be one of the more meaningful insider signals.")
    else:
        grp = {}
        for r in rs:  # one row per insider and company, adding up repeat trades
            k_ = (r["t"], r["who"])
            if k_ in grp:
                g_ = grp[k_]
                g_["value"] += r["value"]
                g_["shares"] += r["shares"]
                g_["n"] += 1
                g_["date"] = max(g_["date"], r["date"])
                g_["after"] = max(r["after"] or 0, g_["after"] or 0) or None  # after the last of several buys
                g_["price"] = g_["value"] / g_["shares"] if g_["shares"] else g_["price"]
            else:
                grp[k_] = {**r, "n": 1}
        rs = sorted([r for r in grp.values() if r["value"] >= 25000], key=lambda r: -r["value"])
        for r in rs:
            if r["n"] > 1:
                r["who"] = f"{r['who']} ({r['n']} trades)"
    for r in rs:
        r["_cmd"] = f"{r['t']} INS"
        r["pct"] = (r["shares"] / (r["after"] - r["shares"]) * 100) if code == "P" and r.get("after") and r["after"] > r["shares"] else None
    total = sum(r["value"] for r in rs)
    notes.insert(0, ("Insiders sell for many reasons (taxes, houses, diversifying), so selling says less than buying. " if code == "S" else
                     "Insiders buy with their own money for one main reason: they think the stock will go up. It is a signal to research, not a guarantee. ") +
                 f"Showing trades of $25,000 or more. {len(rs)} found.")
    cols_ = [("date", "Latest trade", "date"), ("t", "Ticker", "cmd"), ("co", "Company", "text"), ("who", "Who", "text"), ("role", "Role", "text"),
             ("value", "Value", "big"), ("price", "Avg price", "num2"), ("pct", "Stake added %", "num1")]
    return {"title": "Insider buying", "sub": view.lower(), "tabs": [{"param": "view", "options": list(IBUY_VIEWS), "current": view}],
            "kpis": [kpi("Trades shown", len(rs), "num0"), kpi("Total value", total, "big"), kpi("Filings read", nseen, "num0"), kpi("Newest filing", newest or "-", "text")],
            "notes": notes, "blocks": [table(rs[:150], cols_) if rs else {"type": "text", "text": "None in this window yet. The terminal reads new filings every few minutes."}],
            "source": "SEC Form 4 filings (open-market purchases, code P, and sales, code S), read by the terminal from EDGAR's daily index. Click a row for that company's insider page."}


# ------------------------------------------------------------------ WIRE: official news straight from the source (free RSS feeds)
WIRE_FEEDS = {
    "Federal Reserve": ["https://www.federalreserve.gov/feeds/press_all.xml"],
    "SEC": ["https://www.sec.gov/news/pressreleases.rss"],
    "Economic data (BEA)": ["https://apps.bea.gov/rss/rss.xml"],
    "CFTC": ["https://www.cftc.gov/RSS/RSSGP/rssgp.xml"],
}


def rss_items(url):
    """Title, link, date from an RSS or Atom feed. Cached 10 minutes, shared by all users."""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime

    def load():
        hdr = {"User-Agent": rt_config.edgar_identity()} if "sec.gov" in url and has_identity() else BROWSER_UA
        r = requests.get(url, headers=hdr, timeout=20)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        out = []
        for it in root.iter():
            tag = it.tag.split("}")[-1]
            if tag not in ("item", "entry"):
                continue
            get = lambda n: next((c for c in it if c.tag.split("}")[-1] == n), None)
            title = (get("title").text or "").strip() if get("title") is not None else ""
            ln = get("link")
            link = (ln.text or ln.get("href") or "").strip() if ln is not None else ""
            dn = get("pubDate") if get("pubDate") is not None else get("updated") if get("updated") is not None else get("published")
            when = ""
            if dn is not None and dn.text:
                try:
                    when = parsedate_to_datetime(dn.text.strip()).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M")
                except Exception:
                    when = dn.text.strip()[:16]
            if title and link:
                out.append({"title": " ".join(title.split()), "url": link, "when": when})
        return out[:40]
    return cached(("rss", url), 600, load)


@fn("wire", "Official news wire: press releases straight from the Fed, SEC, the government's economic data office and the CFTC", "WIRE · WIRE FED · WIRE SEC", ticker=False, group="Macro")
def wire(t="", a="", src="", **kw):
    names = ["All"] + list(WIRE_FEEDS)
    ar = " ".join(args(a)).lower()
    if not src and ar:
        src = next((n for n in names if ar in n.lower()), "")
    src = next((n for n in names if n.lower() == (src or "").lower()), "All")
    items, failed = [], []
    for name, urls in WIRE_FEEDS.items():
        if src != "All" and name != src:
            continue
        for u in urls:
            try:
                items += [{**x, "from": name} for x in rss_items(u)]
            except Exception:
                failed.append(name)
    cutoff = (dt.datetime.utcnow() - dt.timedelta(days=45)).strftime("%Y-%m-%dT%H:%M")
    items = [x for x in items if not x["when"] or x["when"] >= cutoff]
    items.sort(key=lambda x: x["when"], reverse=True)
    links = [{"title": x["title"], "url": x["url"], "meta": f"{x['from']} · {x['when'].replace('T', ' ')} UTC" if x["when"] else x["from"]} for x in items[:80]]
    notes = ["Straight from the source, no headlines rewritten by anyone. Fed statements, SEC rule changes and enforcement, and new GDP, income and trade data land here first."]
    if failed:
        notes.append("Not answering right now: " + ", ".join(dict.fromkeys(failed)) + ".")
    return {"title": "News wire", "sub": src.lower(), "tabs": [{"param": "src", "options": names, "current": src}], "notes": notes,
            "blocks": [{"type": "links", "title": f"Latest ({len(links)})", "items": links} if links else {"type": "text", "text": "Nothing came back from these sources just now."}],
            "source": "Official RSS feeds of the Federal Reserve, SEC, Bureau of Economic Analysis and CFTC. Refreshed every 10 minutes."}


# ------------------------------------------------------------------ FOLLOW: market accounts on X (official embeds, free)
FOLLOW_DEFAULT = ["KobeissiLetter", "unusual_whales", "WatcherGuru", "BRICSinfo"]
FOLLOW_ABOUT = {"kobeissiletter": "Macro and market commentary", "unusual_whales": "Options flow, politics and market news",
                "watcherguru": "Fast market, crypto and world headlines", "bricsinfo": "News on BRICS countries, trade and currencies"}


FOLLOW_BSKY = {"unusual_whales": "unusualwhales.bsky.social", "watcherguru": "watcher.guru", "bricsinfo": "bricsinfo.bsky.social"}


def bsky_feed(handle, n=15):
    """Public posts from a Bluesky account (free, open API, no key). Cached 2 minutes and shared by all users."""
    def load():
        r = requests.get("https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed",
                         params={"actor": handle, "limit": n, "filter": "posts_no_replies"}, timeout=15)
        r.raise_for_status()
        out = []
        for it in r.json().get("feed", []):
            pst = it.get("post", {})
            rec = pst.get("record", {})
            if it.get("reason"):  # skip reposts of other people
                continue
            rkey = str(pst.get("uri", "")).rsplit("/", 1)[-1]
            out.append({"when": rec.get("createdAt", "")[:19], "text": (rec.get("text") or "").strip(), "who": handle,
                        "name": (pst.get("author") or {}).get("displayName") or handle, "url": f"https://bsky.app/profile/{handle}/post/{rkey}"})
        return out
    return cached(("bsky", handle, n), 120, load)


def follow_file():
    return udir() / "following.json"


def follow_load():
    return own_read(follow_file(), list(FOLLOW_DEFAULT))


@fn("follow", "Following: posts from market accounts on X, like The Kobeissi Letter and Unusual Whales. Add your own.",
    "FOLLOW · FOLLOW ADD handle · FOLLOW DEL handle · FOLLOW RESET", ticker=False, group="Markets")
def follow(t="", a="", **kw):
    import re
    raw = str(a or "").split()
    cmd_ = raw[0].upper() if raw else ""
    lst = follow_load()
    msg = ""
    if cmd_ in ("ADD", "DEL", "RESET"):
        if cmd_ == "RESET":
            lst = list(FOLLOW_DEFAULT)
            msg = "Back to the starting list."
        for h in raw[1:]:
            h = h.strip().lstrip("@").split("/")[-1].split("?")[0]
            if not (re.fullmatch(r"[A-Za-z0-9_]{1,15}", h) or re.fullmatch(r"[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63}){1,4}", h)):
                raise ValueError(f"{h} is not an account name. For X use the part after the @ (KobeissiLetter); for Bluesky use the full handle (watcher.guru).")
            have = [x.lower() for x in lst]
            if cmd_ == "ADD" and h.lower() not in have:
                if len(lst) >= 12:
                    raise ValueError("You can follow up to 12 accounts here. Remove one first.")
                lst.append(h)
                msg = f"Added @{h}."
            if cmd_ == "DEL" and h.lower() in have:
                lst = [x for x in lst if x.lower() != h.lower()]
                msg = f"Removed @{h}."
        wjson(follow_file(), lst)
    isb = lambda h: "." in h
    rows = [{"h": f"@{h}", "about": FOLLOW_ABOUT.get(h.lower(), ""), "where": "Bluesky, live" if isb(h) else "X + live feed" if h.lower() in FOLLOW_BSKY else "X",
             "open": (f"Open on Bluesky|https://bsky.app/profile/{h}" if isb(h) else f"Open on X|https://x.com/{h}"), "del": f"remove|FOLLOW DEL {h}"} for h in lst]
    posts, stale = [], []
    for h in lst:
        b = h if isb(h) else FOLLOW_BSKY.get(h.lower())
        if not b:
            continue
        try:
            got = bsky_feed(b)
            if got and got[0]["when"] < (dt.datetime.utcnow() - dt.timedelta(days=14)).isoformat():
                stale.append(h)
                continue
            posts += [{**x, "x": h} for x in got]
        except Exception:
            continue
    posts.sort(key=lambda x: x["when"], reverse=True)
    for r_ in rows:
        if r_["h"][1:] in stale:
            r_["where"] = "X"
    items = [{"title": x["text"][:280] or "(post)", "url": x["url"],
              "meta": f"@{x['x']} · {x['when'].replace('T', ' ')[:16]} UTC · posted on Bluesky"} for x in posts[:40]]
    xonly = [h for h in lst if (not isb(h) and h.lower() not in FOLLOW_BSKY) or (h in stale and not isb(h))]
    notes = ([msg] if msg else []) + ["Posts are the accounts' own words and opinions, not checked facts."]
    if xonly:
        notes.append("Not on Bluesky: " + ", ".join("@" + h for h in xonly) + ". X shows their posts only to people who are signed in to X, so tap Open on X if there is nothing below.")
    blocks = []
    if items:
        blocks.append({"type": "links", "title": "Latest posts (live, from the accounts' Bluesky pages)", "items": items})
    if xonly:
        blocks.append({"type": "xembed", "handles": xonly})
    return {"title": "Following", "sub": f"{len(lst)} accounts", "notes": notes,
            "blocks": blocks + [
                       form("FOLLOW ADD {handle}", [("handle", "Add an account: X name (KobeissiLetter) or Bluesky handle (watcher.guru)", "")], "Add"),
                       table(rows, [("h", "Account", "text"), ("about", "About", "text"), ("where", "Shown", "text"), ("open", "", "link"), ("del", "", "cmdbtn")])],
            "next": ["FOLLOW RESET"], "source": "Live posts through Bluesky's public API (refreshed every 2 minutes). X posts come from X itself. Each post links to the original."}


# ------------------------------------------------------------------ WORLD: GDELT world news monitor (free, no key, 1 request per 5 s per server)
GDELT_TOPICS = {
    "Markets": '("stock market" OR "wall street" OR "S&P 500" OR nasdaq)',
    "Fed and rates": '("federal reserve" OR "interest rate" OR powell OR "rate cut" OR inflation)',
    "Oil and energy": '(opec OR "oil prices" OR "crude oil" OR "natural gas" OR refinery)',
    "Trade and tariffs": '(tariff OR tariffs OR "trade war" OR "export controls" OR sanctions)',
    "Conflict": '(military OR missile OR airstrike OR invasion OR ceasefire)',
    "China": '(china OR beijing OR yuan OR "xi jinping")',
    "Tech and AI": '("artificial intelligence" OR semiconductor OR nvidia OR chipmaker OR openai)',
    "Crypto": '(bitcoin OR crypto OR ethereum OR stablecoin)',
}
_GD = {"lock": threading.Lock(), "last": 0.0}


def gdelt(params):
    """One GDELT request at a time, at least 5.5 s apart, as GDELT asks. Answers are cached by the caller."""
    if time.time() < _GD.get("block", 0):
        raise RuntimeError("The world news source (GDELT) asked us to slow down. Try again in a couple of minutes.")
    with _GD["lock"]:
        wait = 5.5 - (time.time() - _GD["last"])
        if wait > 0:
            time.sleep(wait)
        try:
            r = requests.get("https://api.gdeltproject.org/api/v2/doc/doc", params={**params, "format": "json"}, headers=BROWSER_UA, timeout=30)
        finally:
            _GD["last"] = time.time()
    txt = r.text.strip()
    if r.status_code != 200 or not txt.startswith("{"):
        loop_log("gdelt", RuntimeError(f"HTTP {r.status_code}: {txt[:120]}"))
        if r.status_code == 429:
            _GD["block"] = time.time() + 120
        raise RuntimeError("The world news source (GDELT) is busy. Try again in a minute.")
    return json.loads(txt)


@fn("world", "World news monitor: what the world's press is covering, and whether the tone is getting better or worse (GDELT)", "WORLD · WORLD OIL · WORLD CHINA", ticker=False, group="Macro", hidden=True)  # hidden: GDELT rate-limits our server
def world(t="", a="", topic="", **kw):
    ar = args(a)
    names = list(GDELT_TOPICS)
    if not topic and ar:
        q_ = " ".join(ar).lower()
        topic = next((n for n in names if q_ in n.lower()), "")
    topic = next((n for n in names if n.lower() == (topic or "").lower()), names[0])
    q = GDELT_TOPICS[topic] + " sourcelang:english"
    arts = cached(("gd_art", topic), 900, lambda: gdelt({"query": q, "mode": "artlist", "maxrecords": 60, "timespan": "1d", "sort": "datedesc"}).get("articles", []))
    try:
        tl = cached(("gd_tone", topic), 1800, lambda: gdelt({"query": q, "mode": "timelinetone", "timespan": "14d"}).get("timeline", []))
    except Exception:
        tl = []
    seen, items = set(), []
    for x in arts:
        tt = (x.get("title") or "").strip()
        k_ = tt.lower()[:70]
        if not tt or k_ in seen:
            continue
        seen.add(k_)
        sd = str(x.get("seendate") or "")
        when = f"{sd[0:4]}-{sd[4:6]}-{sd[6:8]} {sd[9:11]}:{sd[11:13]} UTC" if len(sd) >= 13 else ""
        items.append({"title": tt, "url": x.get("url", ""), "meta": " · ".join(v for v in (x.get("domain", ""), x.get("sourcecountry", ""), when) if v)})
        if len(items) >= 30:
            break
    blocks, kp, notes = [], [], []
    pts = []
    for ser in tl or []:
        for d_ in ser.get("data", []):
            ds = str(d_.get("date", ""))
            if len(ds) >= 8 and num(d_.get("value")) is not None:
                pts.append((f"{ds[0:4]}-{ds[4:6]}-{ds[6:8]}" + (f" {ds[9:11]}:{ds[11:13]}" if len(ds) >= 13 else ""), float(d_["value"])))
        break
    if pts:
        ser_ = pd.Series([v for _, v in pts], index=pd.to_datetime([d for d, _ in pts]))
        daily_ = ser_.resample("1D").mean().dropna()
        if len(daily_) >= 2:
            last, prev7 = float(daily_.iloc[-1]), float(daily_.iloc[:-1].tail(7).mean())
            kp = [kpi("Tone today", last, "num2"), kpi("Tone, past week avg", prev7, "num2"), kpi("Change", last - prev7, "snum2"), kpi("Articles in the last day", len(arts), "num0")]
            notes.append(f"Coverage of {topic.lower()} is {'more negative' if last < prev7 - 0.3 else 'more positive' if last > prev7 + 0.3 else 'about as positive or negative'} than the past week."
                         " Tone runs from very negative (below -5) to positive (above +2); most news sits a little below zero.")
        blocks.append(chart([{"type": "scatter", "x": [d for d, _ in pts], "y": [round(v, 2) for _, v in pts], "line": {"color": AMBER, "width": 1.5}, "name": "Average tone"}],
                            {"yaxis": {"title": "Tone", "zeroline": True}, "showlegend": False}, 260, "Tone of coverage, last 14 days"))
    blocks.append({"type": "links", "title": f"Latest headlines ({len(items)})", "items": items} if items else {"type": "text", "text": "No articles came back for this topic in the last day."})
    return {"title": "World news", "sub": topic.lower(), "kpis": kp, "notes": notes,
            "tabs": [{"param": "topic", "options": names, "current": topic}], "blocks": blocks,
            "source": "GDELT Project: free monitor of world news in many languages (English results here). Refreshed every 15 minutes. Headlines link to the original sites."}


@fn("risk", "Position size: how many contracts or shares for the dollars you want to risk", "RISK MNQ 25 200 · RISK AAPL 5 300", ticker=False, group="Calculators")
def risk(t="", a="", sym="", stop="", dollars="", **kw):
    ar = args(a)
    asked = (sym or (ar[0] if ar else "") or t or "MNQ").upper().strip()
    sym = asked.lstrip("/").removesuffix("=F")
    m_ = re.fullmatch(r"([A-Z0-9]{2,3})[FGHJKMNQUVXZ]\d{1,2}", sym)  # MNQH27: a contract with its month
    if m_ and m_.group(1) in FUT_SPECS:
        sym = m_.group(1)
    if sym not in FUT_SPECS and (asked != sym or T(asked).endswith("=F")):
        raise ValueError(f"We do not know this contract: {asked[:12]}. Known: {', '.join(FUT_SPECS)}.")
    stop_ = num(stop) if num(stop) is not None else (num(ar[1]) if len(ar) > 1 else None)
    usd = num(dollars) if num(dollars) is not None else (num(ar[2]) if len(ar) > 2 else None)
    stop_, usd = stop_ or 25.0, usd or 200.0
    if stop_ <= 0 or usd <= 0:
        raise ValueError("Stop distance and dollars at risk must both be above zero.")
    f_ = form("RISK {sym} {stop} {dollars}", [("sym", "Contract or ticker (NQ, MNQ, ES, CL, GC, or a stock)", sym), ("stop", "Stop distance (points for futures, $ per share for stocks)", f"{stop_:g}"),
                                              ("dollars", "Dollars you are willing to lose", f"{usd:g}")], "Calculate")
    if sym in FUT_SPECS:
        nice, pv, tick = FUT_SPECS[sym]
        per = stop_ * pv
        n = int(usd / per + 1e-9)
        k = [kpi("Contracts", n, "num0"), kpi("Risk per contract", per, "money"), kpi("Total risk", n * per, "money"), kpi("Point value", pv, "money"), kpi("Tick value", pv * tick, "money")]
        notes = [f"{nice}: each point is ${pv:,g}. A {stop_:g}-point stop risks ${per:,.0f} per contract, so ${usd:,.0f} of risk allows {n} contract{'s' if n != 1 else ''}."]
        if sym in ("CL", "ES", "NG", "HG", "SI"):
            notes.append(f"This is the future. There is also a stock called {sym}: its Game plan page sizes shares.")
        if n == 0:
            micro = FUT_MICRO.get(sym)
            notes.append(f"One contract already risks more than your limit. " + (f"Try the micro, {micro}." if micro else "Use a tighter stop or a smaller product."))
        rows = [{"s": k_, "n": v[0], "pv": v[1], "tv": v[1] * v[2], "c": int(usd / (stop_ * v[1]) + 1e-9), "go": f"use|RISK {k_} {stop_:g} {usd:g}"}
                for k_, v in FUT_SPECS.items() if (k_ in FUT_INDEX if sym in FUT_INDEX else k_ == sym or FUT_MICRO.get(k_) == sym or FUT_MICRO.get(sym) == k_)]
        return {"title": "RISK", "sub": "position size", "kpis": k, "notes": notes,
                "blocks": [f_] + ([] if len(rows) < 2 else [table(rows, [("s", "Symbol", "text"), ("n", "Contract", "text"), ("pv", "$ per point", "num2"), ("tv", "$ per tick", "num2"), ("c", "Contracts at this stop", "num0"), ("go", "", "cmdbtn")], title="Same stop on the other index futures" if sym in FUT_INDEX else "Same stop, big and small contract")]),
                "source": "Standard CME contract specs. Excludes commissions and slippage. Not advice."}
    n = int(usd / stop_ + 1e-9)
    try:
        px = paper_price(sym)
    except Exception:
        px = None
    k = [kpi("Shares", n, "num0"), kpi("Total risk", n * stop_, "money"), kpi("Position value", n * px if px else None, "money"), kpi("Price", px), kpi("Stop as % of price", stop_ / px * 100 if px else None, "pct1")]
    return {"title": "RISK", "sub": "position size", "kpis": k, "notes": [f"A ${stop_:g} stop per share with ${usd:,.0f} at risk allows {n} shares of {sym}."], "blocks": [f_],
            "source": "Excludes commissions and slippage. Not advice."}


# ------------------------------------------------------------------ BREADTH / UVOL / SQZ: market-wide screens from the price store
def store_matrix(days=320):
    """Closes and volumes for every stock in the price store, one column per ticker (shared for 30 minutes)."""
    def load():
        none = ValueError("The end-of-day price store is still being built. Try again after tonight's update.")
        if not STORE_DB.exists():
            raise none
        since = (dt.date.today() - dt.timedelta(days=int(days * 1.5))).isoformat()
        c = _store_conn()
        try:
            ds = [r[0] for r in c.execute("SELECT DISTINCT d FROM bars WHERE d>=? ORDER BY d", (since,))]
            ts = [r[0] for r in c.execute("SELECT DISTINCT t FROM bars WHERE d>=? ORDER BY t", (since,))]
            if not ds:
                raise none
            at_d, at_t = {x: i for i, x in enumerate(ds)}, {x: i for i, x in enumerate(ts)}
            cl_, vo_ = np.full((len(ds), len(ts)), np.nan), np.full((len(ds), len(ts)), np.nan)
            for t_, d_, c_, v_ in c.execute("SELECT t, d, c, v FROM bars WHERE d>=?", (since,)):
                i, j = at_d.get(d_), at_t.get(t_)
                if i is not None and j is not None:  # the nightly update may add a row in between
                    cl_[i, j], vo_[i, j] = np.nan if c_ is None else c_, np.nan if v_ is None else v_
        finally:
            c.close()
        cl, vo = (pd.DataFrame(x, index=pd.to_datetime(ds), columns=ts) for x in (cl_, vo_))
        # keep real US trading days only: crypto and FX also trade on weekends and holidays,
        # so a date counts only when most tickers have a bar that day
        cnt = cl.notna().sum(axis=1)
        good = (cl.index.dayofweek < 5) & (cnt >= 0.5 * cnt.rolling(20, min_periods=1).max())
        cl, vo = cl[good], vo[good]
        return cl.tail(days), vo.tail(days)
    return cached(("storemx", days), 1800, load)


def store_stocks(cols):
    """Only company shares: drop funds, indexes, futures and crypto, keep names from the SEC list when we have it."""
    skip = STORE_FUNDS | {x for v in MKT_GROUPS.values() for x in v} | set(WL_DEFAULT) | {e for e, _ in ROT_ETFS}
    names = {}
    try:
        t2c, _ = sec_tickers()
        names = {k: v[1] for k, v in t2c.items()}
    except Exception:
        pass
    keep = [c for c in cols if c not in skip and not any(ch in c for ch in "^=") and not c.endswith("-USD") and (not names or c in names)]
    return keep, names


@fn("breadth", "Market breadth: how many stocks are rising, above their averages, and making new highs or lows", "BREADTH", ticker=False, group="Markets")
def breadth(t="", a="", **kw):
    return cached(("p_breadth",), 1800, _breadth_build, disk=True, swr=12 * 3600)


def _breadth_build():
    cl, _ = store_matrix()
    stocks, _ = store_stocks(cl.columns)
    c = cl[stocks].ffill(limit=3)
    if len(c) < 60 or len(stocks) < 50:
        raise ValueError("Not enough stored prices yet. The price store fills in after a few nightly updates.")
    chg = c.pct_change(fill_method=None)
    adv, dec = (chg > 0).sum(axis=1), (chg < 0).sum(axis=1)
    ma50, ma200 = c.rolling(50).mean(), c.rolling(200).mean()
    a50 = (c > ma50).sum(axis=1) / ma50.notna().sum(axis=1).replace(0, np.nan) * 100
    a200 = (c > ma200).sum(axis=1) / ma200.notna().sum(axis=1).replace(0, np.nan) * 100
    hi, lo = c.rolling(252, min_periods=200).max(), c.rolling(252, min_periods=200).min()
    nh, nl = ((c >= hi) & hi.notna()).sum(axis=1), ((c <= lo) & lo.notna()).sum(axis=1)
    w = c.index[-126:]
    last = c.index[-1]
    x = [d.strftime("%Y-%m-%d") for d in w]
    spy = cl["SPY"].reindex(w) if "SPY" in cl.columns else None
    l50, l200 = float(a50.iloc[-1]), float(a200.iloc[-1]) if pd.notna(a200.iloc[-1]) else None
    if l50 >= 65:
        mood = "Broad strength: most stocks are above their 50-day average, so the rally is not just a few big names."
    elif l50 >= 45:
        mood = "Mixed: about half of stocks are above their 50-day average. Leadership is narrow or rotating."
    elif l50 >= 25:
        mood = "Weak: most stocks are below their 50-day average, even if the big indexes look fine."
    else:
        mood = "Washed out: very few stocks are above their 50-day average. Readings this low often come near short-term lows, but not always."
    d50 = l50 - float(a50.iloc[-6]) if pd.notna(a50.iloc[-6]) else None
    traces = [{"type": "scatter", "x": x, "y": a50.reindex(w).round(1).tolist(), "name": "% above 50-day", "line": {"width": 2}},
              {"type": "scatter", "x": x, "y": a200.reindex(w).round(1).tolist(), "name": "% above 200-day", "line": {"width": 2, "dash": "dot"}}]
    if spy is not None:
        traces.append({"type": "scatter", "x": x, "y": spy.round(2).tolist(), "name": "SPY", "yaxis": "y2", "line": {"width": 1.5, "color": "#8e8e90"}})
    net = (adv - dec).reindex(w)
    k = [kpi("Rising stocks", int(adv.iloc[-1]), "num0"), kpi("Falling stocks", int(dec.iloc[-1]), "num0"), kpi("% above 50-day", l50, "pct1"),
         kpi("% above 200-day", l200, "pct1"), kpi("New 52-week highs", int(nh.iloc[-1]), "num0"), kpi("New 52-week lows", int(nl.iloc[-1]), "num0")]
    notes = [mood]
    if d50 is not None:
        notes.append(f"In the last week the share above the 50-day average went {'up' if d50 >= 0 else 'down'} {abs(d50):.0f} points.")
    return {"title": "BREADTH", "sub": "market breadth", "kpis": k, "notes": notes,
            "blocks": [chart(traces, {"showlegend": True, "legend": {"orientation": "h", "y": 1.1}, "yaxis": {"title": "% of stocks", "range": [0, 100]},
                                      "yaxis2": {"overlaying": "y", "side": "right", "showgrid": False, "title": "SPY"}}, 380, "Share of stocks above their averages, with SPY"),
                       chart([{"type": "bar", "x": x, "y": net.astype(int).tolist(), "name": "Rising minus falling",
                               "marker": {"color": ["rgba(61,220,132,.6)" if v_ >= 0 else "rgba(255,95,86,.6)" for v_ in net]}}],
                             {"yaxis": {"title": "stocks"}}, 260, "Rising minus falling stocks each day")],
            "next": ["UVOL", "ROT", "MKT"],
            "source": f"The terminal's end-of-day price store: {len(stocks):,} US stocks, as of the close on {last:%b %d, %Y}. Funds and indexes left out."}


UVOL_VIEWS = ["Up on big volume", "Down on big volume", "All"]


@fn("uvol", "Unusual volume: stocks trading far more shares than normal today", "UVOL", ticker=False, group="Markets")
def uvol(t="", a="", view="", **kw):
    view = view if view in UVOL_VIEWS else UVOL_VIEWS[0]
    return cached(("p_uvol", view), 1800, lambda: _uvol_build(view), disk=True, swr=12 * 3600)


def _uvol_build(view):
    cl, vo = store_matrix(60)
    stocks, names = store_stocks(cl.columns)
    last = cl.index[-1]
    cand, allr = [], []
    for s_ in stocks:
        c_, v_ = cl[s_], vo[s_]
        if pd.isna(c_.iloc[-1]) or pd.isna(v_.iloc[-1]) or pd.isna(c_.iloc[-2]):
            continue
        base = v_.iloc[-21:-1].dropna()
        if len(base) < 15 or base.mean() <= 0:
            continue
        px_, ratio = float(c_.iloc[-1]), float(v_.iloc[-1] / base.mean())
        allr.append(ratio)
        dollar = float((v_.iloc[-21:-1] * c_.iloc[-21:-1]).mean())
        if px_ < 3 or dollar < 5e6:
            continue
        cand.append((s_, px_, ratio, float(v_.iloc[-1]), float(base.mean()), (c_.iloc[-1] / c_.iloc[-2] - 1) * 100))
    mkt_x = float(np.median(allr)) if allr else 1.0  # how busy the whole market was (options expiry, index rebalancing)
    rows = []
    for s_, px_, ratio, vol_, avg_, d1 in cand:
        rel = ratio / max(mkt_x, 1.0)
        if ratio < 2 or rel < 2:
            continue
        if (view == UVOL_VIEWS[0] and d1 <= 0) or (view == UVOL_VIEWS[1] and d1 >= 0):
            continue
        rows.append({"t": s_, "name": names.get(s_, ""), "last": px_, "d1": d1, "vol": vol_, "avg": avg_, "x": ratio, "rel": rel, "_cmd": f"{s_} GP 3M"})
    rows.sort(key=lambda r: -r["rel"])
    return {"title": "UVOL", "sub": "unusual volume", "tabs": [{"param": "view", "options": UVOL_VIEWS, "current": view}],
            "notes": [f"{len(rows)} stocks traded at least 2 times their normal volume on {last:%b %d}, and at least 2 times busier than the market as a whole. "
                      "Big volume means big interest, often news, earnings or a large fund moving in or out. It says something is happening, not which way it goes next. "
                      "Only stocks over $3 that normally trade $5M+ a day are shown."]
                     + ([f"The whole market traded {mkt_x:.1f} times its normal volume that day (option expiry and index rebalancing days do this), so each stock is compared with that."]
                        if mkt_x >= 1.3 else []),
            "blocks": [table(rows[:75], [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("last", "Last", "num2"), ("d1", "Day", "spct1"),
                                         ("vol", "Volume", "big"), ("avg", "Normal (20-day)", "big"), ("x", "x normal", "num1"), ("rel", "x the market", "num1")], "Unusual volume")
                       if rows else {"type": "text", "text": "Nothing unusual in this view on the last trading day."}],
            "next": ["BREADTH", "SCR", "IBUY"],
            "source": f"The terminal's end-of-day price store, close of {last:%b %d, %Y}. Volume compared with the 20 trading days before."}


def sec_bytes(url, timeout=60):
    ua = {"User-Agent": rt_config.edgar_identity(), "Accept-Encoding": "gzip, deflate"}
    _sec_turn()
    r = requests.get(url, headers=ua, timeout=timeout)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.content


def ftd_latest():
    """The newest half-month SEC fails-to-deliver file: {ticker: [latest date, latest fails, max fails, days listed, price]}."""
    def load():
        import zipfile
        d0 = dt.date.today()
        for back in range(0, 4):
            y, m = d0.year, d0.month - back
            while m <= 0:
                y, m = y - 1, m + 12
            for half in ("b", "a"):
                raw = sec_bytes(f"https://www.sec.gov/files/data/fails-deliver-data/cnsfails{y}{m:02d}{half}.zip")
                if not raw:
                    continue
                zf = zipfile.ZipFile(io.BytesIO(raw))
                text = zf.read(zf.namelist()[0]).decode("latin-1")
                agg = {}
                for line in text.splitlines()[1:]:
                    p = line.split("|")
                    if len(p) < 6 or not p[2].strip():
                        continue
                    d_, sym, q = p[0].strip(), p[2].strip().upper(), num(p[3])
                    if not q:
                        continue
                    a_ = agg.setdefault(sym, [d_, q, q, 0, num(p[5])])
                    if d_ >= a_[0]:
                        a_[0], a_[1], a_[4] = d_, q, num(p[5])
                    a_[2], a_[3] = max(a_[2], q), a_[3] + 1
                return {"file": f"{y}-{m:02d} {'second' if half == 'b' else 'first'} half", "rows": agg}
        return None
    return cached(("ftd",), 12 * 3600, load, disk=True)


@fn("sqz", "Short squeeze watch: stocks with heavy failed trades, rising volume and price momentum", "SQZ", ticker=False, group="Markets")
def sqz(t="", a="", **kw):
    if not has_identity():
        return sec_setup("SQZ", "short squeeze watch")
    return cached(("p_sqz",), 1800, _sqz_build, disk=True, swr=24 * 3600)


def _sqz_build():
    f = ftd_latest()
    if not f:
        raise RuntimeError("The SEC fails-to-deliver file could not be loaded right now. Try again later.")
    cl, vo = store_matrix(60)
    stocks, names = store_stocks(cl.columns)
    rows = []
    for s_ in stocks:
        r_ = f["rows"].get(s_)
        if not r_ or pd.isna(cl[s_].iloc[-1]):
            continue
        avgv = vo[s_].iloc[-21:-1].mean()
        if not avgv or pd.isna(avgv) or cl[s_].iloc[-1] < 2:
            continue
        pct = r_[2] / avgv * 100
        if pct < 5:
            continue
        c_ = cl[s_].dropna()
        m1 = (c_.iloc[-1] / c_.iloc[-22] - 1) * 100 if len(c_) > 22 else None
        vx = float(vo[s_].iloc[-5:].mean() / avgv)
        score = min(pct, 100) * 0.5 + max(min(m1 or 0, 60), -20) * 0.4 + min(vx, 5) * 6
        rows.append({"t": s_, "name": names.get(s_, ""), "last": float(c_.iloc[-1]), "fails": r_[2], "pct": pct, "days": r_[3], "m1": m1, "vx": vx, "score": score, "_cmd": f"{s_} GP 3M"})
    rows.sort(key=lambda r: -r["score"])
    return {"title": "SQZ", "sub": "short squeeze watch",
            "notes": ["Fails to deliver are trades that did not settle on time, often because shares sold short could not be borrowed. Lots of them, next to rising price and volume, is one ingredient of a squeeze. "
                      "This is a watch list, not a prediction: most names here never squeeze.",
                      f"Fails data is from the SEC's {f['file']} file, which arrives two to four weeks late. Price and volume are from the last close."],
            "blocks": [table(rows[:60], [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("last", "Last", "num2"), ("fails", "Most fails in a day", "big"),
                                         ("pct", "Fails vs daily volume", "pct1"), ("days", "Days with fails", "num0"), ("m1", "1M", "spct1"), ("vx", "Volume x normal (5d)", "num1"),
                                         ("score", "Watch score", "num0")], "Squeeze watch list")
                       if rows else {"type": "text", "text": "No stocks stand out in the latest fails file."}],
            "next": ["UVOL", "BREADTH", "IBUY"],
            "source": "SEC fails-to-deliver data (sec.gov) and the terminal's end-of-day price store. Watch score: up to 50 points for fails vs volume, up to 30 for recent volume, up to 24 for the one-month move. Not advice."}


# ------------------------------------------------------------------ 0.14 to 0.16: Treasury, FX, Energy, dividends, 13F funds, scorecard, 10-K changes, ETFs, IPOs
import re
def cache_peek(key):
    """The last saved value for a cache key, however old, without fetching anything. None if never saved."""
    hit = S.CACHE.get(key)
    if hit:
        return hit[1]
    path = DATA / "cache" / (hashlib.sha1(repr(key).encode()).hexdigest() + ".json")
    try:
        return json.loads(path.read_text(encoding="utf-8"))["v"]
    except Exception:
        return None


def hosted():
    return os.environ.get("RT_MODE", "").strip().lower() == "hosted"


def ago(days):
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def flag_row(check, result, flag, meaning):
    return {"c": check, "r": result, "s": flag, "m": meaning}


FLAG_COLS = [("c", "Check", "text"), ("r", "Result", "text"), ("s", "Flag", "impact"), ("m", "What it means", "text")]


# ---- TSY: Treasury and the national debt (Treasury Fiscal Data, free, no key)
FISCAL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"


def fiscal(path, params):
    def load():
        r = requests.get(FISCAL + path, params=params, timeout=40, headers=UA)
        r.raise_for_status()
        return r.json().get("data", [])
    return cached(("fiscal2", path, undated(sorted(params.items()))), 6 * 3600, load, disk=True, swr=3 * 86400)


def undated(x):
    """The same question asked tomorrow should find today's copy: every date in it is written as the number of days ago."""
    def days(m):
        try:
            return f"{(dt.date.today() - dt.date.fromisoformat(m.group(0))).days}d"
        except ValueError:
            return m.group(0)
    return re.sub(r"\d{4}-\d{2}-\d{2}", days, repr(x))


@fn("tsy", "Treasury and the national debt: total debt, the government's cash, what it pays in interest", "TSY", ticker=False, group="Macro")
def tsy_debt(t="", a="", **kw):
    missing, blocks, got = [], [], []
    ask = (("total debt", "v2/accounting/od/debt_to_penny", {"fields": "record_date,tot_pub_debt_out_amt,debt_held_public_amt",
                                                             "filter": f"record_date:gte:{ago(3660)}", "sort": "record_date", "page[size]": "5000"}),
           ("the cash balance", "v1/accounting/dts/operating_cash_balance", {"fields": "record_date,open_today_bal", "sort": "record_date", "page[size]": "1000",
                                                                             "filter": f"account_type:eq:Treasury General Account (TGA) Closing Balance,record_date:gte:{ago(730)}"}),
           ("interest rates", "v2/accounting/od/avg_interest_rates", {"fields": "record_date,security_desc,avg_interest_rate_amt", "sort": "record_date", "page[size]": "2000",
                                                                      "filter": f"security_desc:in:(Total Interest-bearing Debt,Treasury Bills,Treasury Notes,Treasury Bonds),record_date:gte:{ago(3660)}"}),
           ("interest cost", "v2/accounting/od/interest_expense", {"fields": "record_date,month_expense_amt", "sort": "record_date", "page[size]": "2000",
                                                                   "filter": f"expense_catg_desc:eq:INTEREST EXPENSE ON PUBLIC ISSUES,record_date:gte:{ago(1200)}"}))
    for nm, path_, par_ in ask[1:]:  # all four at once: the loop below then picks up each answer
        ahead(("fiscal", path_), lambda path_=path_, par_=par_: fiscal(path_, par_))
    for nm, path_, par_ in ask:
        try:
            got.append(fiscal(path_, par_))
        except Exception:
            got.append([])
            missing.append(nm)
    debt, tga, rates, intr = got
    k, notes = [], []
    if debt:
        last = debt[-1]
        tot, pub = num(last["tot_pub_debt_out_amt"]), num(last["debt_held_public_amt"])
        yr = [r for r in debt if r["record_date"] <= ago(365)]
        added = tot - num(yr[-1]["tot_pub_debt_out_amt"]) if yr else None
        k += [kpi("Total national debt", tot, "big"), kpi("Held by the public", pub, "big"), kpi("Added in the last year", added, "big")]
        if added:
            notes.append(f"The debt grew by about ${added / 1e12:.2f} trillion in the last year, roughly ${added / 365 / 1e9:.1f} billion a day. "
                         "It grows when the government spends more than it collects in taxes.")
        step = max(1, len(debt) // 600)
        pts = debt[::step] + ([debt[-1]] if (len(debt) - 1) % step else [])
        blocks.append(chart([{"type": "scatter", "x": [r["record_date"] for r in pts], "y": [round(num(r["tot_pub_debt_out_amt"]) / 1e12, 3) for r in pts], "name": "Total debt",
                              "line": {"color": AMBER, "width": 2}},
                             {"type": "scatter", "x": [r["record_date"] for r in pts], "y": [round(num(r["debt_held_public_amt"]) / 1e12, 3) for r in pts], "name": "Held by the public",
                              "line": {"color": WHITE, "width": 1.5}}],
                            {"showlegend": True, "legend": {"orientation": "h", "y": 1.12}, "yaxis": {"title": "$ trillions"}}, 300, "National debt, last 10 years"))
    if tga:
        cash = num(tga[-1]["open_today_bal"])
        k.append(kpi("Government cash (TGA)", cash * 1e6 if cash else None, "big"))
        blocks.append(chart([{"type": "scatter", "x": [r["record_date"] for r in tga], "y": [round(num(r["open_today_bal"]) / 1e3, 1) for r in tga], "name": "Cash",
                              "line": {"color": "#3ddc84", "width": 2}}], {"yaxis": {"title": "$ billions"}}, 240,
                            "The government's checking account (Treasury General Account), last 2 years"))
        notes.append("The government's cash balance matters for markets: when it rises, money is pulled out of the banking system; when it falls, money flows back in.")
    if rates:
        series = {}
        for r in rates:
            series.setdefault(r["security_desc"], []).append((r["record_date"], num(r["avg_interest_rate_amt"])))
        tot_r = series.get("Total Interest-bearing Debt", [])
        if tot_r:
            k.append(kpi("Average rate on the debt", tot_r[-1][1], "pct2"))
        names_ = {"Total Interest-bearing Debt": "All debt", "Treasury Bills": "Bills (under 1 year)", "Treasury Notes": "Notes (2-10 years)", "Treasury Bonds": "Bonds (20-30 years)"}
        blocks.append(chart([{"type": "scatter", "x": [d_ for d_, _ in v], "y": [x for _, x in v], "name": names_.get(nm, nm), "line": {"width": 2 if nm.startswith("Total") else 1.3}}
                             for nm, v in series.items()],
                            {"showlegend": True, "legend": {"orientation": "h", "y": 1.15}, "yaxis": {"title": "% a year"}}, 280, "Average interest rate the government pays"))
    if intr:
        by = {}
        for r in intr:
            by[r["record_date"]] = by.get(r["record_date"], 0) + (num(r["month_expense_amt"]) or 0)
        months = sorted(by)
        t12 = sum(by[m_] for m_ in months[-12:]) if len(months) >= 12 else None
        k.append(kpi("Interest paid, last 12 months", t12, "big"))
        if t12:
            notes.append(f"Interest to holders of US debt ran about ${t12 / 1e9:,.0f} billion over the last 12 months, about ${t12 / 365 / 1e9:.1f} billion a day.")
        blocks.append(chart([{"type": "bar", "x": months[-36:], "y": [round(by[m_] / 1e9, 1) for m_ in months[-36:]], "name": "Interest", "marker": {"color": "rgba(255,176,0,.7)"}}],
                            {"yaxis": {"title": "$ billions a month"}}, 240, "Interest paid each month on debt held by the public"))
    if missing:
        notes.append("Could not load right now: " + ", ".join(missing) + ".")
    if not k:
        raise RuntimeError("Treasury data is not answering right now. Try again in a few minutes.")
    return {"title": "TSY", "sub": "Treasury and the national debt", "kpis": k, "notes": notes, "blocks": blocks, "next": ["YCRV", "AUC", "FED"],
            "source": "U.S. Treasury Fiscal Data: Debt to the Penny, Daily Treasury Statement, Average Interest Rates, Interest Expense. Updated daily or monthly."}


# ---- FX: currencies (ECB rates via Frankfurter, free)
FX_MAJORS = [("EUR", "Euro"), ("JPY", "Japanese yen"), ("GBP", "British pound"), ("CAD", "Canadian dollar"), ("CHF", "Swiss franc"), ("AUD", "Australian dollar"),
             ("CNY", "Chinese yuan"), ("MXN", "Mexican peso"), ("INR", "Indian rupee"), ("BRL", "Brazilian real"), ("KRW", "South Korean won"), ("SEK", "Swedish krona")]
FRANK = "https://api.frankfurter.dev/v1/"


def frank(path, params):
    def load():
        r = requests.get(FRANK + path, params=params, timeout=30, headers=UA)
        r.raise_for_status()
        return r.json()
    return cached(("frank2", undated([path] + sorted(params.items()))), 3600, load, disk=True, swr=3 * 86400)


@fn("fx", "Currencies: how the US dollar is doing against the world, plus a converter", "FX · FX 100 EUR JPY", ticker=False, group="Macro")
def fx(t="", a="", **kw):
    ar = args(a)
    ts = frank(f"{ago(400)}..", {"base": "USD", "symbols": ",".join(c for c, _ in FX_MAJORS)})
    rates = ts.get("rates") or {}
    dates = sorted(rates)
    if len(dates) < 2:
        raise RuntimeError("Currency rates are not answering right now. Try again in a few minutes.")
    last = rates[dates[-1]]

    def back(days):
        target = (dt.date.fromisoformat(dates[-1]) - dt.timedelta(days=days)).isoformat()
        d_ = [d for d in dates if d <= target]
        return rates[d_[-1]] if d_ else None
    p1, p30, p365 = rates[dates[-2]], back(30), back(365)
    rows = []
    for c, nm in FX_MAJORS:
        v = last.get(c)
        if not v:
            continue

        def ch(p, c=c, v=v):
            return (v / p[c] - 1) * 100 if p and p.get(c) else None
        rows.append({"c": c, "name": nm, "rate": v, "inv": 1 / v, "d1": ch(p1), "m1": ch(p30), "y1": ch(p365)})
    m1s = [r["m1"] for r in rows if r["m1"] is not None]
    y1s = [r["y1"] for r in rows if r["y1"] is not None]
    k = [kpi("Dollar vs majors, 1 month", sum(m1s) / len(m1s) if m1s else None, "spct1"), kpi("Dollar vs majors, 1 year", sum(y1s) / len(y1s) if y1s else None, "spct1"),
         kpi("Euro (USD per EUR)", 1 / last["EUR"] if last.get("EUR") else None, "num4"), kpi("Yen per dollar", last.get("JPY"), "num2")]
    notes = ["Positive numbers mean the dollar got stronger: one dollar buys more of that currency. A strong dollar makes imports and travel abroad cheaper for Americans "
             "and hurts US companies that sell a lot overseas."]
    blocks = []
    if len(ar) >= 3 and num(ar[0]) is not None:
        amt, f_, to_ = num(ar[0]), ar[1], ar[2]
        lat = frank("latest", {"base": "USD"}).get("rates") or {}
        lat["USD"] = 1.0
        if f_ in lat and to_ in lat:
            out = amt * lat[to_] / lat[f_]
            notes.insert(0, f"{amt:,.2f} {f_} = {out:,.2f} {to_} (European Central Bank rate, {dates[-1]}).")
        else:
            notes.insert(0, "That currency is not in the free ECB list. Try codes like USD, EUR, JPY, GBP, CAD, MXN.")
    blocks.append(form("FX {amount} {from} {to}", [("amount", "Amount", ar[0] if ar else "100"), ("from", "From", ar[1] if len(ar) > 1 else "USD"),
                                                  ("to", "To", ar[2] if len(ar) > 2 else "EUR")], "Convert"))
    blocks.append(table(rows, [("c", "Code", "text"), ("name", "Currency", "text"), ("rate", "Per 1 USD", "num4"), ("inv", "USD per 1", "num4"),
                               ("d1", "Dollar 1D", "spct2"), ("m1", "Dollar 1M", "spct1"), ("y1", "Dollar 1Y", "spct1")], "The dollar against major currencies"))
    show = ["EUR", "JPY", "GBP", "CNY", "MXN", "CAD"]
    base = rates[dates[0]]
    blocks.append(chart([{"type": "scatter", "x": dates, "y": [round(rates[d][c] / base[c] * 100, 2) if rates[d].get(c) and base.get(c) else None for d in dates], "name": c,
                          "line": {"width": 1.6}} for c in show],
                        {"showlegend": True, "legend": {"orientation": "h", "y": 1.12}, "yaxis": {"title": "start = 100, up = stronger dollar"}}, 320,
                        "The dollar against six currencies over the last year"))
    return {"title": "FX", "sub": "currencies", "kpis": k, "notes": notes, "blocks": blocks, "next": ["ENERGY", "YCRV", "MKT"],
            "source": f"European Central Bank reference rates via Frankfurter, as of {dates[-1]}. Set once a day around 4 PM Central European Time."}


# ---- ENERGY: oil and gas prices plus weekly inventories (Yahoo futures, EIA data via FRED)
ENERGY_FUT = [("CL=F", "WTI crude oil", "$ per barrel"), ("BZ=F", "Brent crude oil", "$ per barrel"), ("NG=F", "Natural gas", "$ per million BTU"),
              ("RB=F", "Gasoline (RBOB)", "$ per gallon"), ("HO=F", "Heating oil and diesel", "$ per gallon")]
ENERGY_INV = [("WCESTUS1", "Crude oil (not counting the reserve)"), ("WGTSTUS1", "Gasoline"), ("WDISTUS1", "Distillates (diesel, heating oil)"),
              ("WCSSTUS1", "Strategic Petroleum Reserve")]


def eia_weekly(sid):
    """Weekly EIA series from its public history page (no key): [(YYYY-MM-DD, thousand barrels)]."""
    def load():
        r = requests.get(f"https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s={sid}&f=W", timeout=40, headers=UA)
        r.raise_for_status()
        out = []
        mon = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
        for row in re.findall(r"<td class=['\"]?B6['\"]?>(.*?)</tr>", r.text, re.S | re.I):
            lab = re.search(r"(\d{4})-([A-Za-z]{3})", row)
            if not lab:
                continue
            yr, m0 = int(lab.group(1)), mon.get(lab.group(2), 1)
            for md, val in re.findall(r"<td class=['\"]?B5['\"]?>\s*(\d{2}/\d{2})(?:&nbsp;)?\s*</td>\s*<td class=['\"]?B3['\"]?>\s*([\d,]+)", row, re.I):
                mm, dd = int(md[:2]), int(md[3:])
                y_ = yr + 1 if mm < m0 else yr
                out.append((f"{y_:04d}-{mm:02d}-{dd:02d}", float(val.replace(",", ""))))
        out.sort()
        if len(out) < 60:
            raise RuntimeError(f"EIA page for {sid} had no data")
        return out[-1200:]
    return cached(("eia", sid), 6 * 3600, load, disk=True, swr=3 * 86400)


@fn("energy", "Energy: oil, gas and gasoline prices plus weekly US inventories", "ENERGY", ticker=False, group="Macro")
def energy(t="", a="", **kw):
    px = closes([c for c, _, _ in ENERGY_FUT], "1y").ffill()
    rows, k = [], []
    for c, nm, unit in ENERGY_FUT:
        if c not in px or px[c].dropna().empty:
            continue
        s = px[c].dropna()
        rows.append({"t": c, "name": nm, "unit": unit, "last": float(s.iloc[-1]), "d1": moved(px, c), "m1": back(s, months=1), "y1": back(s, years=1), "_cmd": f"{c} GP 1Y"})
    for r in rows[:3]:
        k.append(kpi(r["name"], r["last"], "num2"))
    blocks = [table(rows, [("t", "Future", "cmd"), ("name", "What", "text"), ("last", "Price", "num2"), ("unit", "Unit", "text"), ("d1", "1D", "spct2"),
                           ("m1", "1M", "spct1"), ("y1", "1Y", "spct1")], "Prices (front-month futures)")]
    if "CL=F" in px and "BZ=F" in px:
        w = px[["CL=F", "BZ=F"]].dropna()
        blocks.append(chart([{"type": "scatter", "x": [d.strftime("%Y-%m-%d") for d in w.index], "y": w[c].round(2).tolist(), "name": nm, "line": {"width": 1.8}}
                             for c, nm in (("CL=F", "WTI"), ("BZ=F", "Brent"))], {"showlegend": True, "legend": {"orientation": "h", "y": 1.12},
                                                                              "yaxis": {"title": "$ per barrel"}}, 280, "Oil over the last year"))
    notes = []
    if True:
        inv, crude = [], None
        for sid, nm in ENERGY_INV:
            try:
                obs = eia_weekly(sid)
            except Exception as e:
                loop_log(f"eia {sid}", e)
                continue
            if len(obs) < 60:
                continue
            last_d, last_v = obs[-1]
            prev_v = obs[-2][1]
            ld = dt.date.fromisoformat(last_d)
            past = [v for d_, v in obs if any(abs((dt.date.fromisoformat(d_) - ld.replace(year=ld.year - y)).days) <= 4 for y in range(1, 6))]
            avg5 = sum(past) / len(past) if past else None
            yr = [v for d_, v in obs if d_ <= (ld - dt.timedelta(days=364)).isoformat()]
            inv.append({"name": nm, "last": last_v / 1e3, "wk": (last_v - prev_v) / 1e3, "y1": (last_v / yr[-1] - 1) * 100 if yr else None,
                        "v5": (last_v / avg5 - 1) * 100 if avg5 else None, "date": last_d})
            if sid == "WCESTUS1":
                crude = obs[-156:]
        if inv:
            k.append(kpi("Crude inventories, weekly change (M bbl)", inv[0]["wk"], "snum1"))
            blocks.append(table(inv, [("name", "US inventories", "text"), ("last", "Million barrels", "num1"), ("wk", "Weekly change", "snum1"),
                                      ("y1", "vs 1 year ago", "spct1"), ("v5", "vs 5-year normal", "spct1"), ("date", "Week ending", "date")], "Weekly inventories"))
            notes.append("Inventories falling faster than normal means demand is using up supply, which tends to push prices up. Rising inventories point the other way. "
                         "The report comes out Wednesdays at 10:30 AM Eastern.")
        if crude:
            blocks.append(chart([{"type": "scatter", "x": [d_ for d_, _ in crude], "y": [round(v / 1e3, 1) for _, v in crude], "name": "Crude",
                                  "line": {"color": AMBER, "width": 2}}], {"yaxis": {"title": "million barrels"}}, 240, "US crude oil inventories, last 3 years"))
        if not inv:
            notes.append("Weekly inventories could not be loaded from the EIA right now.")
    return {"title": "ENERGY", "sub": "oil, gas and inventories", "kpis": k, "notes": notes, "blocks": blocks, "next": ["COT", "FX", "MKT"],
            "source": "Futures prices: Yahoo Finance (delayed). Inventories: U.S. Energy Information Administration, Weekly Petroleum Status Report history."}


# ---- DIV / DIVCAL: dividend safety and the dividend calendar (Yahoo Finance)
DIV_UNIVERSE = ["AAPL", "MSFT", "JPM", "JNJ", "PG", "KO", "PEP", "XOM", "CVX", "ABBV", "MRK", "PFE", "HD", "MCD", "WMT", "COST", "V", "MA", "AVGO", "TXN",
                "CSCO", "IBM", "INTC", "QCOM", "ORCL", "UNH", "LLY", "BMY", "AMGN", "GILD", "CAT", "DE", "HON", "MMM", "UPS", "UNP", "LMT", "RTX", "GD", "NOC",
                "T", "VZ", "CMCSA", "DIS", "SBUX", "NKE", "TGT", "LOW", "BAC", "WFC", "C", "GS", "MS", "BLK", "SCHW", "USB", "PNC", "TFC", "AXP", "MET",
                "PRU", "AFL", "ALL", "TRV", "CB", "O", "PLD", "SPG", "AMT", "VICI", "NEE", "DUK", "SO", "D", "AEP", "EXC", "XEL", "ED", "WEC", "KMI",
                "WMB", "OKE", "EPD", "ET", "MPLX", "PSX", "VLO", "MPC", "COP", "EOG", "MO", "PM", "BTI", "KHC", "GIS", "K", "HSY", "CL", "KMB", "CLX",
                "ADP", "PAYX", "ITW", "EMR", "SWK", "GPC", "LEG", "WBA", "CVS", "ABT", "MDT", "TROW", "BEN", "ARCC", "MAIN", "SCHD", "VYM", "JEPI", "SPY"]


def div_gap(days):
    """The usual number of days between payments, or None. Special payments in between do not move it."""
    d = [dt.date.fromisoformat(x) for x in days]
    mid = lambda n_: (lambda g: g[len(g) // 2] if g else None)(sorted((b_ - a_).days for a_, b_ in zip(d, d[n_:])))
    return 182 if 330 <= (mid(2) or 0) <= 400 else mid(1)  # twice a year is often a small one and a large one, four and eight months apart


def div_freq(gap):
    """Payments a year for that gap. One known payment counts as once a year."""
    return next((n_ for top, n_ in ((10, 52), (20, 24), (45, 12), (75, 6), (135, 4), (270, 2)) if gap and gap <= top), 1)


def div_years(hist):
    """{year: [usual payment times payments a year, all payments added up]} of the whole history. The first one is not the sum: a payment that slides
    over New Year, or a first year that began in autumn, would look like a cut or a raise."""
    by = {}
    for ds, v in hist:
        by.setdefault(ds[:4], []).append((ds, v))
    out, gap = {}, None
    for y in sorted(by):
        before = [ds for ds, _ in hist if ds < y][-1:]
        gap = div_gap(before + [ds for ds, _ in by[y]]) or gap
        v = sorted(x for _, x in by[y])
        out[y] = [(v[len(v) // 2] + v[(len(v) - 1) // 2]) / 2 * div_freq(gap), sum(v)]
    return out


def div_data(t):
    def load():
        ahead(("info", t), lambda: info(t))
        s = yft(t).dividends
        d = info(t) or {}
        hist = [[pd.Timestamp(i).strftime("%Y-%m-%d"), float(v)] for i, v in s.items() if v and v > 0] if s is not None and len(s) else []
        name = d.get("longName") or d.get("shortName") or t
        prop = d.get("sector") == "Real Estate" or "REIT" in (d.get("industry") or "") or bool(re.search(r"\bL\.? ?P\.?$|\bPartners\b", name))
        return {"name": d.get("shortName") or d.get("longName") or t, "price": num(d.get("currentPrice") or d.get("regularMarketPrice") or d.get("navPrice") or d.get("previousClose")),
                "payout": num(d.get("payoutRatio")), "exdiv": d.get("exDividendDate"), "hist": hist[-60:], "years": div_years(hist), "prop": prop, "cur": d.get("currency") or "USD",
                "type": d.get("quoteType") or "EQUITY"}
    return cached(("divd2", t), 24 * 3600, load, disk=True, swr=7 * 86400)


def div_cash(t):
    """Free cash flow, cash from operations and dividends paid, last full year."""
    def load():
        c = yft(t).cashflow
        pick = lambda names_: next((num(c.loc[n_].iloc[0]) for n_ in names_ if n_ in c.index), None)
        return {"fcf": pick(["Free Cash Flow"]), "ocf": pick(["Operating Cash Flow"]), "paid": pick(["Cash Dividends Paid", "Common Stock Dividend Paid"])}
    return cached(("divcf2", t), 86400, load, disk=True, swr=7 * 86400)


def div_summary(t, d):
    hist = (d or {}).get("hist") or []
    if not hist:
        return None
    today = dt.date.today()
    last_d = hist[-1][0]
    last = dt.date.fromisoformat(last_d)
    gap = div_gap([ds for ds, _ in hist[-13:]])
    freq = div_freq(gap)
    step = gap or 365
    if (today - last).days > step * 1.5 + 20:
        return None  # it stopped paying
    annual = sum(v for ds, v in hist if (last - dt.date.fromisoformat(ds)).days < 365 - 180 / freq)  # one year of payments: never the same one twice
    nxt, confirmed = None, False
    ex = d.get("exdiv")
    if isinstance(ex, (int, float)) and ex > 0:
        exd = dt.datetime.utcfromtimestamp(ex).date().isoformat()
        if exd > last_d:
            nxt, confirmed = exd, True
    if not nxt:
        n_ = last
        while n_ < today or n_ == last:
            n_ += dt.timedelta(days=step)
        nxt = n_.isoformat()
    price, pay = d.get("price"), d.get("payout")
    return {"annual": annual, "freq": freq, "last_amt": hist[-1][1], "last_ex": last_d, "next": nxt, "confirmed": confirmed,
            "yield": annual / price * 100 if price else None, "payout": pay * 100 if pay and pay > 0 and not d.get("prop") else None}


FREQ_WORD = {1: "once a year", 2: "twice a year", 4: "every quarter", 12: "every month", 52: "every week"}


def _div_names():
    mine = [x for x in dict.fromkeys(port_tickers() + wl_all()) if TICKER_RE.fullmatch(x) and not any(ch in x for ch in "^=") and not x.endswith("-USD")]
    return mine, list(dict.fromkeys(mine + DIV_UNIVERSE))


def div_fill(budget=40):
    """Background: keep dividend data for the calendar's universe fresh, a few tickers at a time."""
    t0 = time.time()
    for n_ in DIV_UNIVERSE:
        if time.time() - t0 > budget:
            return
        if cache_peek(("divd2", n_)) is None:
            try:
                div_data(n_)
            except Exception as e:
                loop_log(f"div {n_}", e)
            time.sleep(0.5)


DIVCAL_VIEWS = ["Next 30 days", "Highest yield", "Everything"]


@fn("divcal", "Dividend calendar: upcoming ex-dividend dates for big dividend payers and your own stocks", "DIVCAL", ticker=False, group="Markets")
def divcal(t="", a="", view="", **kw):
    view = view if view in DIVCAL_VIEWS else DIVCAL_VIEWS[0]
    mine, names = _div_names()
    rows, waiting, fetched = [], 0, 0
    for n_ in names:
        d = cache_peek(("divd2", n_))
        if d is None and (n_ in mine or (not hosted() and fetched < 12)):
            try:
                d = div_data(n_)
                fetched += 1
            except Exception:
                d = None
        if d is None:
            waiting += 1
            continue
        s = div_summary(n_, d)
        if not s:
            continue
        rows.append({"ex": s["next"], "est": "" if s["confirmed"] else "estimated", "t": n_, "name": d.get("name", ""), "amt": s["last_amt"], "yield": s["yield"],
                     "freq": FREQ_WORD.get(s["freq"], f"{s['freq']} times a year"), "payout": s["payout"], "mine": "Your stock" if n_ in mine else "", "_cmd": f"{n_} DIV"})
    if view == DIVCAL_VIEWS[0]:
        rows = sorted([r for r in rows if r["ex"] <= (dt.date.today() + dt.timedelta(days=30)).isoformat()], key=lambda r: r["ex"])
    elif view == DIVCAL_VIEWS[1]:
        rows = sorted([r for r in rows if r["yield"]], key=lambda r: -r["yield"])
    else:
        rows = sorted(rows, key=lambda r: r["ex"])
    notes = ["To get the next payment you must own the stock before its ex-dividend date. Buying on or after that day means the payment goes to the seller. "
             "\"Estimated\" dates are worked out from the company's usual schedule; confirmed ones come from the company's announcement."]
    if waiting:
        notes.append(f"Still loading {waiting} of {len(names)} stocks. They fill in over the next few minutes.")
    return {"title": "DIVCAL", "sub": "dividend calendar", "tabs": [{"param": "view", "options": DIVCAL_VIEWS, "current": view}], "notes": notes,
            "blocks": [table(rows, [("ex", "Ex-dividend", "date"), ("est", "", "text"), ("t", "Ticker", "cmd"), ("name", "Name", "text"), ("amt", "Per share", "num3"),
                                    ("yield", "Yield", "pct2"), ("freq", "Paid", "text"), ("payout", "Payout ratio", "pct0"), ("mine", "", "text")], "Dividends")
                       if rows else {"type": "text", "text": "Nothing in this view yet."}],
            "next": ["CAL", "SCREEN"], "source": "Yahoo Finance dividend history and announced ex-dividend dates. Covers about 120 large dividend payers plus your watchlist and portfolio."}


@fn("div", "Dividend safety: is the payout covered by profits and cash, and has it grown?", "AAPL DIV")
def div(t="", a="", **kw):
    t = T(t)
    ahead(("divcash", t), lambda: div_cash(t))
    d = div_data(t)
    s = div_summary(t, d)
    if not s:
        return {"title": f"{t} DIV", "sub": "dividends", "ctx": t, "blocks": [{"type": "text", "text": f"{t} does not pay a regular dividend right now."}],
                "next": [f"{t} SCORE", "DIVCAL"], "source": "Yahoo Finance"}
    years = d.get("years") or {}
    this_year = str(dt.date.today().year)
    full = sorted(y for y in years if y < this_year)
    rate = {y: years[y][0] for y in full}
    streak = 0
    for i in range(len(full) - 1, 0, -1):
        if rate[full[i]] > rate[full[i - 1]] * 1.001 and int(full[i]) - int(full[i - 1]) == 1:
            streak += 1
        else:
            break
    cuts = [y for i, y in enumerate(full) if i and (rate[y] < rate[full[i - 1]] * 0.9 or int(y) - int(full[i - 1]) > 1) and int(y) >= int(this_year) - 10]
    checks, known = [], False
    p = s["payout"]
    cf_ = {}
    try:
        cf_ = div_cash(t)
    except Exception:
        pass
    if d.get("prop") and cf_.get("ocf") and cf_["ocf"] > 0 and cf_.get("paid"):
        known, p = True, abs(cf_["paid"]) / cf_["ocf"] * 100
        checks.append(flag_row("Payout (share of the cash from operations)", f"{p:.0f}%", "OK" if p <= 85 else ("Look" if p <= 100 else "Risk"),
                               ("Leaves some cash after the dividend. " if p <= 85 else "Nearly all the cash goes to the dividend. " if p <= 100 else "It paid out more than the business brought in. ") +
                               "Real estate companies and partnerships are judged by cash here, because their buildings and pipes lose value on paper and make profit look too small."))
    elif p is not None:
        known = True
        checks.append(flag_row("Payout ratio (share of profit paid out)", f"{p:.0f}%", "OK" if p <= 60 else ("Look" if p <= 85 else "Risk"),
                               "Under 60% leaves room to keep paying in a bad year." if p <= 60 else
                               "Most of the profit goes to the dividend, so there is little cushion." if p <= 85 else
                               "Paying out nearly everything it earns, or more, leaves no cushion." if p <= 100 else "Paying out more than it earns cannot last without borrowing."))
    if not d.get("prop") and cf_.get("fcf") is not None and cf_.get("paid"):
        known = True
        cover = cf_["fcf"] / abs(cf_["paid"])
        checks.append(flag_row("Cash cover (free cash flow / dividends)", f"{cover:.1f}x", "OK" if cover >= 1.5 else ("Look" if cover >= 1 else "Risk"),
                               "Cash coming in easily pays the dividend." if cover >= 1.5 else "Cash covers the dividend, but only just." if cover >= 1 else
                               "The company paid out more cash than it made last year."))
    checks.append(flag_row("Years of raises in a row", str(streak), "OK" if streak >= 10 else ("Look" if streak >= 3 else "n/a"),
                           "A long record of raises means management treats the dividend as a priority." if streak >= 10 else
                           "Some history of raises." if streak >= 3 else "No steady raising record yet."))
    checks.append(flag_row("Cuts in the last 10 years", ", ".join(cuts) if cuts else "None", "Risk" if cuts else "OK",
                           "The usual payment was lower than the year before, or left out. It can happen again." if cuts else
                           "No cuts found in the last 10 years."))
    inf = info(t) or {}
    td, tc, eb = num(inf.get("totalDebt")), num(inf.get("totalCash")), num(inf.get("ebitda"))
    if td is not None and tc is not None and eb and eb > 0:
        nd = (td - tc) / eb
        lo_, hi_ = (6, 8) if d.get("prop") else (2.5, 4)  # buildings and pipelines are bought with loans: about 5 to 6 times is usual there
        checks.append(flag_row("Debt (net debt / yearly earnings)", "net cash" if nd <= 0 else f"{nd:.1f}x", "OK" if nd < lo_ else ("Look" if nd < hi_ else "Risk"),
                               ("Usual for this kind of company, which buys with loans." if d.get("prop") and nd > 2.5 else "Debt is low, so the dividend does not compete with lenders.") if nd < lo_ else
                               "Moderate debt. In a downturn, lenders get paid before shareholders." if nd < hi_ else "Heavy debt can squeeze the dividend if business slows."))
    risks, looks = sum(1 for c_ in checks if c_["s"] == "Risk"), sum(1 for c_ in checks if c_["s"] == "Look")
    verdict = "Not enough data" if not known else "At risk" if risks >= 2 else ("Watch" if risks or looks >= 2 else "Looks safe")
    usd = d.get("cur", "USD") == "USD"
    amt = f"${s['last_amt']:.3f}" if usd else f"{s['last_amt']:.3f} {'pence' if d['cur'] == 'GBp' else d['cur']}"
    k = [kpi("Dividend yield", s["yield"], "pct2"), kpi("Per share, last 12 months", s["annual"], "money" if usd else "num3"), kpi("Paid out of cash from operations" if d.get("prop") else "Payout ratio", p, "pct0"),
         kpi("Years of raises", streak, "num0"), kpi("Next ex-dividend" + ("" if s["confirmed"] else " (est.)"), s["next"], "text"), kpi("Safety", verdict, "text")]
    yrs = full[-12:]
    blocks = [table(checks, FLAG_COLS, "Dividend safety checks"),
              chart([{"type": "bar", "x": yrs, "y": [round(years[y][1], 4) for y in yrs], "name": "Dividends per share", "marker": {"color": "rgba(61,220,132,.7)"}}],
                    {"xaxis": {"type": "category"}, "yaxis": {"title": "$ per share" if usd else "per share"}}, 240, "Dividends paid per share each year")]
    return {"title": f"{t} DIV", "sub": f"dividends · {d.get('name', t)}", "ctx": t, "kpis": k,
            "notes": [f"Pays {FREQ_WORD.get(s['freq'], str(s['freq']) + ' times a year')}, {amt} a share last time (ex-dividend {s['last_ex']}). Verdict: {verdict}. "
                      + ("Neither the payout nor the cash behind it is known, so there is no verdict on safety. " if not known else "") +
                      "This is a quick screen, not a promise: companies can change dividends at any board meeting."],
            "blocks": blocks, "next": [f"{t} SCORE", "DIVCAL", f"{t} FA"],
            "source": "Yahoo Finance dividend history, payout ratio, cash flow statement and balance sheet."}


# ---- SCORE: five plain checks on a company
def income_by_year(t):
    """Yearly sales and profit {date: [sales, net income]}, kept a day."""
    def load():
        st = yft(t).income_stmt
        if st is None or "Total Revenue" not in st.index:
            return {}
        ni = next((k_ for k_ in ("Net Income", "Net Income Common Stockholders") if k_ in st.index), None)
        return {str(c)[:10]: [num(st.loc["Total Revenue", c]), num(st.loc[ni, c]) if ni else None] for c in st.columns}
    return cached(("scoreinc2", t), 86400, load, disk=True, swr=7 * 86400)


def sales_by_year(t):
    """Yearly sales {date: dollars}."""
    return {k_: v[0] for k_, v in income_by_year(t).items()}


@fn("score", "Company scorecard: growth, profits, debt, cash and price in five plain checks", "AAPL SCORE")
def score(t="", a="", **kw):
    t = T(t)
    ahead(("sales", t), lambda: sales_by_year(t))
    d = info(t) or {}
    if (d.get("quoteType") or "EQUITY") != "EQUITY":
        raise ValueError(f"The scorecard is for company stocks. For a fund, try {t} ETF.")
    try:
        inc = sales_by_year(t)
    except Exception:
        inc = {}
    ys = sorted(k_ for k_, v in inc.items() if v)
    g, om = None, None
    if len(ys) >= 2 and inc[ys[0]] and inc[ys[0]] > 0 and inc[ys[-1]] > 0:
        g = ((inc[ys[-1]] / inc[ys[0]]) ** (1 / (len(ys) - 1)) - 1) * 100
    elif d.get("revenueGrowth") is not None:
        g = num(d.get("revenueGrowth")) * 100
    checks = []
    if g is not None:
        checks.append(flag_row("Growth: sales per year", f"{g:+.1f}%" + (f" over {len(ys) - 1} years" if len(ys) >= 2 else ""), "OK" if g >= 5 else ("Look" if g >= 0 else "Risk"),
                               "Sales are growing at a healthy pace." if g >= 10 else "Sales are growing slowly." if g >= 5 else
                               "Sales are flat or barely growing." if g >= 0 else "Sales are shrinking."))
    om = d.get("operatingMargins")
    if om is not None:
        om = num(om) * 100
        roe = d.get("returnOnEquity")
        checks.append(flag_row("Profit: operating margin", f"{om:.1f}%" + (f", return on equity {num(roe) * 100:.0f}%" if roe is not None else ""),
                               "OK" if om >= 15 else ("Look" if om >= 0 else "Risk"),
                               "Keeps a good share of every sale as profit." if om >= 15 else "Profitable, but on thin margins." if om >= 0 else "Loses money on its core business."))
    td, tc, eb = num(d.get("totalDebt")), num(d.get("totalCash")), num(d.get("ebitda"))
    bank = d.get("sector") == "Financial Services" and (not eb or any(w in (d.get("industry") or "").lower() for w in MONEY_FIRMS))
    if bank:
        checks.append(flag_row("Debt", "not meaningful here", "n/a", "Banks, brokers and insurers hold their customers' money, and it is not counted as debt. So more cash than debt says nothing about safety."))
    elif td is not None and tc is not None and tc >= td:
        checks.append(flag_row("Debt", "more cash than debt", "OK", "Has more cash than debt, so a bad year will not sink it."))
    elif td is not None and eb and eb > 0:
        nd = (td - (tc or 0)) / eb
        checks.append(flag_row("Debt: net debt / yearly earnings", f"{nd:.1f}x", "OK" if nd < 2 else ("Look" if nd < 4 else "Risk"),
                               "Debt is easy to carry." if nd < 2 else "A fair amount of debt." if nd < 4 else "Heavy debt: watch interest costs and refinancing."))
    elif td:
        checks.append(flag_row("Debt", "debt with no earnings to cover it", "Risk", "Has debt but no operating earnings to pay it down."))
    fcf, ni = num(d.get("freeCashflow")), num(d.get("netIncomeToCommon"))
    if fcf is not None and not bank:
        conv = fcf / ni if ni and ni > 0 else None
        fx_ = fx_fix(d)
        cu = cur_iso(d.get("financialCurrency") if fx_.get("fx_bad") else d.get("currency")) or "USD"
        cu = "$" if cu == "USD" else cu + " "
        fcf = fx_.get("fcf") or fcf
        checks.append(flag_row("Cash: free cash flow", (cu + (f"{fcf / 1e9:.1f}B" if abs(fcf) >= 1e9 else f"{fcf / 1e6:.0f}M")) + (f", {conv * 100:.0f}% of profit" if conv else ""),
                               "OK" if fcf > 0 and (conv or (0 if ni is not None else 1)) >= 0.8 else ("Look" if fcf > 0 else "Risk"),
                               "Reports a loss, but still brings in cash. Find out why: often pay in shares or money paid ahead by customers." if fcf > 0 and ni is not None and ni <= 0 else
                               "Profits turn into real cash." if fcf > 0 and (conv is None or conv >= 0.8) else
                               "Makes cash, but less than its reported profit." if fcf > 0 else "Burns cash: it needs outside money or savings to keep going."))
    tpe, fpe = num(d.get("trailingPE")), num(d.get("forwardPE"))
    if not tpe and num(d.get("trailingEps")) and num(d.get("trailingEps")) > 0 and num(d.get("currentPrice")):
        tpe = num(d.get("currentPrice")) / num(d.get("trailingEps"))
    pe = tpe if tpe and tpe > 0 else None
    fwd_txt = ""
    if fpe and fpe > 0 and pe:
        odd = fpe < pe * 0.35
        fwd_txt = f" (forward {fpe:.1f}{', looks off: it would need profits to nearly triple next year' if odd else ''})"
    if pe:
        checks.append(flag_row("Price: P/E (price / last 12 months' profit per share)", f"{pe:.1f}{fwd_txt}", "OK" if pe < 30 else "Look",
                               "Cheap compared with the market (around 20)." if pe < 15 else "About average." if pe < 30 else
                               "Expensive: the price assumes strong growth ahead." if pe < 50 else "Very expensive: needs years of fast growth to justify."))
    else:
        checks.append(flag_row("Price: P/E", "not meaningful", "Look", "No profit to compare the price with, so it is valued on hopes for the future."))
    good = sum(1 for c_ in checks if c_["s"] == "OK")
    k = [kpi("Checks passed", f"{good} of {len(checks)}", "text"), kpi("Sales growth / year", g, "spct1"), kpi("Operating margin", om, "pct1"), kpi("P/E", pe, "num1"),
         kpi("Market value", num(d.get("marketCap")), "big")]
    return {"title": f"{t} SCORE", "sub": f"scorecard · {d.get('shortName') or t}", "ctx": t, "kpis": k,
            "notes": ["Five quick checks a careful investor would run first. Green is a good sign, red is worth a closer look, not a verdict. "
                      "Always read why on the Financials and Valuation pages before deciding anything."],
            "blocks": [table(checks, FLAG_COLS, "Scorecard")], "next": [f"{t} FA", f"{t} DCF", f"{t} DIV", f"{t} OWN"],
            "source": books_to(d) + "Yahoo Finance company data and income statements. Not advice."}


# ---- CUSIP to ticker: from the SEC's own fails-to-deliver files (they list both), with a company-name fallback
def cusip_map():
    def load():
        import zipfile
        out, got = {}, 0
        d0 = dt.date.today()
        for back in range(0, 7):
            y, m = d0.year, d0.month - back
            while m <= 0:
                y, m = y - 1, m + 12
            for half in ("b", "a"):
                if got >= 6:
                    break
                raw = sec_bytes(f"https://www.sec.gov/files/data/fails-deliver-data/cnsfails{y}{m:02d}{half}.zip")
                if not raw:
                    continue
                got += 1
                zf = zipfile.ZipFile(io.BytesIO(raw))
                for line in zf.read(zf.namelist()[0]).decode("latin-1").splitlines()[1:]:
                    p = line.split("|")
                    if len(p) > 2 and p[1].strip() and p[2].strip():
                        out.setdefault(p[1].strip().upper(), p[2].strip().upper())
        if not out:
            raise RuntimeError("no fails files")
        try:
            known = set(sec_tickers()[0])
            for c_, s_ in list(out.items()):
                if s_ not in known and len(s_) >= 3 and f"{s_[:-1]}-{s_[-1]}" in known:
                    out[c_] = f"{s_[:-1]}-{s_[-1]}"
        except Exception:
            pass
        return out
    return cached(("cusipmap2",), 7 * 86400, load, disk=True, swr=60 * 86400)


NAME_STOP = {"INC", "CORP", "CORPORATION", "CO", "COMPANY", "LTD", "LIMITED", "PLC", "HOLDINGS", "HLDGS", "HLDG", "GROUP", "GRP", "THE", "NEW", "DEL", "LP", "LLC",
             "NV", "SA", "AG", "SE", "CL", "CLASS", "A", "B", "C", "COM", "SHS", "ORD", "ADR", "SPONSORED", "SPON", "INTL", "INTERNATIONAL", "TR", "TRUST"}
NAME_ABBR = {"FINL": "FINANCIAL", "TECHNOLOGIES": "TECHNOLOGY", "SVCS": "SERVICES", "MGMT": "MANAGEMENT", "PPTYS": "PROPERTIES", "PHARMACEUTICALS": "PHARMA",
             "PHARMACEUTICAL": "PHARMA", "SYS": "SYSTEMS", "COMMUNICATIONS": "COMMUNICATION", "COMMS": "COMMUNICATION", "ENTMT": "ENTERTAINMENT", "BANCORPORATION": "BANCORP"}


def name_key(s):
    w = re.sub(r"[^A-Z0-9 ]", " ", str(s).upper().replace("&", " AND ")).split()
    return " ".join(NAME_ABBR.get(x, x) for x in w if x not in NAME_STOP)


def name_map():
    def load():
        t2c, _ = sec_tickers()
        out = {}
        for tk, (cik, title) in t2c.items():
            out.setdefault(name_key(title), tk)
        return out
    return cached(("namemap2",), 7 * 86400, load, swr=30 * 86400)


def ticker_for(cusip, name, cm=None, nm=None):
    cm = cm if cm is not None else {}
    nm = nm if nm is not None else {}
    return cm.get(str(cusip).upper()) or nm.get(name_key(name)) or ""


def _maps():
    cm = cache_peek(("cusipmap2",)) or cache_peek(("cusipmap",)) or {}  # built in the background; never download inside a page request
    if not cm and not hosted():
        try:
            cm = cusip_map()
        except Exception:
            cm = {}
    try:
        nm = name_map()
    except Exception:
        nm = {}
    return cm, nm


# ---- FUNDS / OWN: 13F holdings of about 50 well-known funds
F13_FUNDS = [
    ("BERKSHIRE", "Berkshire Hathaway", "Warren Buffett", 1067983, "BERKSHIRE"), ("BRIDGEWATER", "Bridgewater Associates", "Ray Dalio's firm", 1350694, "BRIDGEWATER"),
    ("PERSHING", "Pershing Square", "Bill Ackman", 1336528, "PERSHING"), ("SCION", "Scion Asset Management", "Michael Burry", 1649339, "SCION"),
    ("ARK", "ARK Investment Management", "Cathie Wood", 1697748, "ARK"), ("RENAISSANCE", "Renaissance Technologies", "Jim Simons' firm", 1037389, "RENAISSANCE"),
    ("CITADEL", "Citadel Advisors", "Ken Griffin", 1423053, "CITADEL"), ("TIGER", "Tiger Global Management", "Chase Coleman", 1167483, "TIGER"),
    ("APPALOOSA", "Appaloosa", "David Tepper", 1656456, "APPALOOSA"), ("BAUPOST", "Baupost Group", "Seth Klarman", 1061768, "BAUPOST"),
    ("THIRDPOINT", "Third Point", "Dan Loeb", 1040273, "THIRD POINT"), ("DUQUESNE", "Duquesne Family Office", "Stanley Druckenmiller", 1536411, "DUQUESNE"),
    ("SOROS", "Soros Fund Management", "George Soros' firm", 1029160, "SOROS"), ("ICAHN", "Icahn Enterprises", "Carl Icahn", 921669, "ICAHN"),
    ("GREENLIGHT", "Greenlight Capital", "David Einhorn", 1079114, "GREENLIGHT"), ("LONEPINE", "Lone Pine Capital", "Stephen Mandel's firm", 1061165, "LONE PINE"),
    ("COATUE", "Coatue Management", "Philippe Laffont", 1135730, "COATUE"), ("VIKING", "Viking Global Investors", "Andreas Halvorsen", 1103804, "VIKING"),
    ("ELLIOTT", "Elliott Investment Management", "Paul Singer's firm", 1791786, "ELLIOTT"), ("TWOSIGMA", "Two Sigma Investments", "quant fund", 1179392, "TWO SIGMA"),
    ("DESHAW", "D. E. Shaw", "quant fund", 1009207, "SHAW"), ("MILLENNIUM", "Millennium Management", "Israel Englander", 1273087, "MILLENNIUM"),
    ("POINT72", "Point72", "Steve Cohen", 1603466, "POINT72"), ("FUNDSMITH", "Fundsmith", "Terry Smith", 1569205, "FUNDSMITH"),
    ("AKRE", "Akre Capital Management", "Chuck Akre's firm", 1112520, "AKRE"), ("HIMALAYA", "Himalaya Capital", "Li Lu", 1709323, "HIMALAYA"),
    ("PABRAI", "Dalal Street (Pabrai Funds)", "Mohnish Pabrai", 1549575, "DALAL"), ("GATES", "Gates Foundation Trust", "Bill Gates' foundation", 1166559, "GATES"),
    ("OAKTREE", "Oaktree Capital Management", "Howard Marks", 949509, "OAKTREE"), ("VALUEACT", "ValueAct Holdings", "activist", 1418814, "VALUEACT"),
    ("TRIAN", "Trian Fund Management", "Nelson Peltz", 1345471, "TRIAN"), ("STARBOARD", "Starboard Value", "Jeff Smith", 1517137, "STARBOARD"),
    ("JANA", "Jana Partners", "Barry Rosenstein", 1159159, "JANA"), ("GLENVIEW", "Glenview Capital", "Larry Robbins", 1138995, "GLENVIEW"),
    ("MAVERICK", "Maverick Capital", "Lee Ainslie", 934639, "MAVERICK"), ("ALTIMETER", "Altimeter Capital", "Brad Gerstner", 1541617, "ALTIMETER"),
    ("WHALEROCK", "Whale Rock Capital", "Alex Sacerdote", 1387322, "WHALE ROCK"), ("MARKEL", "Markel Group", "Tom Gayner", 1096343, "MARKEL"),
    ("FAIRHOLME", "Fairholme Capital", "Bruce Berkowitz", 1056831, "FAIRHOLME"), ("TWEEDY", "Tweedy, Browne", "value investors", 732905, "TWEEDY"),
    ("FIRSTEAGLE", "First Eagle Investment", "global value", 1325447, "FIRST EAGLE"), ("DODGECOX", "Dodge & Cox", "value investors", 200217, "DODGE"),
    ("PRIMECAP", "Primecap Management", "growth investors", 763212, "PRIMECAP"), ("GOTHAM", "Gotham Asset Management", "Joel Greenblatt", 1510387, "GOTHAM"),
    ("DAVIS", "Davis Selected Advisers", "Chris Davis", 1036325, "DAVIS"), ("YACKTMAN", "Yacktman Asset Management", "value investors", 905567, "YACKTMAN"),
    ("HARRIS", "Harris Associates (Oakmark)", "Bill Nygren's firm", 813917, "HARRIS"), ("DRAGONEER", "Dragoneer Investment Group", "Marc Stad", 1602189, "DRAGONEER"),
]
F13_DIR = DATA / "f13"


def f13_parse(xml):
    """Holdings from a 13F information table, one row per security (options kept apart)."""
    agg = {}
    for blk in re.findall(r"<(?:\w+:)?infoTable>(.*?)</(?:\w+:)?infoTable>", xml or "", re.S):
        def g(tag):
            m = re.search(rf"<(?:\w+:)?{tag}>(.*?)</(?:\w+:)?{tag}>", blk, re.S)
            return m.group(1).strip() if m else ""
        cusip, pc = g("cusip").upper(), g("putCall").upper()
        if not cusip:
            continue
        r = agg.setdefault((cusip, pc), {"cusip": cusip, "name": g("nameOfIssuer"), "cls": g("titleOfClass"), "pc": pc, "value": 0.0, "shares": 0.0})
        r["value"] += num(g("value")) or 0
        if g("sshPrnamtType").upper() == "SH":
            r["shares"] += num(g("sshPrnamt")) or 0
    return sorted(agg.values(), key=lambda r: -r["value"])


def f13_filing(cik, acc):
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
    idx = sec_get(base + "index.json")
    items = [(i["name"], num(i.get("size")) or 0) for i in idx["directory"]["item"]]
    xmls = [(n, s) for n, s in items if n.lower().endswith(".xml") and n.lower() != "primary_doc.xml"]
    if not xmls:
        return []
    pick = next((n for n, s in xmls if "info" in n.lower()), max(xmls, key=lambda x: x[1])[0])
    return f13_parse(sec_text(base + pick))


def f13_update(budget=90):
    """Background: read new 13F filings for the tracked funds, a few at a time."""
    if not has_identity():
        return 0
    F13_DIR.mkdir(parents=True, exist_ok=True)
    t0, done = time.time(), 0
    for key, name, mgr, cik, kw_ in F13_FUNDS:
        if time.time() - t0 > budget:
            break
        f = F13_DIR / f"{cik}.json"
        try:
            old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        except Exception:
            old = None
        if old and time.time() - old.get("checked", 0) < 12 * 3600:
            continue
        rec = {"key": key, "name": name, "mgr": mgr, "cik": cik, "checked": time.time()}
        try:
            sub = sec_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
            ent = sub.get("name", "")
            rec["entity"] = ent
            if kw_.upper() not in ent.upper():
                rec["error"] = f"SEC number belongs to {ent}"
                wjson(f, rec)
                continue
            r = sub["filings"]["recent"]
            hits = [(r["accessionNumber"][i], r["filingDate"][i], r["reportDate"][i]) for i in range(len(r["form"])) if r["form"][i] == "13F-HR"]
            if not hits:
                rec["error"] = "no 13F filings found"
                wjson(f, rec)
                continue
            if old and old.get("acc") == hits[0][0] and old.get("hold") is not None:
                old["checked"] = time.time()
                wjson(f, old)
                continue
            hold = f13_filing(cik, hits[0][0])
            prev = None
            if len(hits) > 1:
                prev = old["hold"] if old and old.get("acc") == hits[1][0] else f13_filing(cik, hits[1][0])
            rec.update({"acc": hits[0][0], "filed": hits[0][1], "period": hits[0][2], "prev_period": hits[1][2] if len(hits) > 1 else "", "hold": hold, "prev": prev})
            wjson(f, rec)
            done += 1
        except Exception as e:
            loop_log(f"13f {key}", e)
    # Also rebuild once after the update that knows about splits, and when the summary no longer matches the fund list (a fund added, removed or its SEC number corrected)
    summ = _f13_json("_summary.json") or []
    if done or not (F13_DIR / "_splits.json").exists() or {int(x["cik"]) for x in summ if str(x.get("cik") or "").isdigit()} != {int(f[3]) for f in F13_FUNDS if (F13_DIR / f"{f[3]}.json").exists()}:
        f13_rebuild()
    return done


def f13_splits(recs):
    """Splits between two filings, {cusip: [[day, ratio]]}, so that a split does not look like buying. Only asked for where the price per share
    and the number of shares in the filings jumped the opposite way, that is a few dozen of thousands of stocks."""
    cm, nm = _maps()
    if not cm:
        return None
    ask, votes = {}, {}
    for r in recs:
        old = {h["cusip"]: h for h in r.get("prev") or [] if not h["pc"] and h["shares"] and h["value"]}
        for h in r.get("hold") or []:
            o = old.get(h["cusip"]) if not h["pc"] and h["shares"] and h["value"] else None
            more, price = (h["shares"] / o["shares"], (o["value"] / o["shares"]) / (h["value"] / h["shares"])) if o else (1, 1)
            if not 0.72 < more < 1.4 and 0.5 < price / more < 2:
                ask[h["cusip"]] = ticker_for(h["cusip"], h["name"], cm, nm)
                votes[h["cusip"]] = votes.get(h["cusip"], 0) + 1
    ask = {c_: ask[c_] for c_ in sorted(ask, key=lambda c_: -votes[c_])[:300]}
    return {c_: sp for c_, sp in zip(ask, pmap(lambda t_: split_history(t_) if t_ else [], list(ask.values()), n=4)) if sp}


def f13_prev(r, splits):
    """{cusip: shares held a quarter before, in today's shares}, or None without an earlier filing."""
    if r.get("prev") is None:
        return None
    out = {}
    for h in r["prev"]:
        if not h["pc"]:
            f = 1.0
            for d, x in (splits or {}).get(h["cusip"]) or []:
                f *= x if str(r.get("prev_period") or "9") < d <= str(r.get("period") or "") else 1
            out[h["cusip"]] = h["shares"] * f
    return out


def _chg(cur, prev_sh, value=0):
    if prev_sh is None:
        return "New", None
    if not cur and value:
        return "", None  # a bond: reported in dollars, not in shares
    if not cur:
        return "Sold all", -100.0
    pct = (cur / prev_sh - 1) * 100 if prev_sh else None
    if pct is None:
        return "", None
    return ("Added" if pct > 5 else "Trimmed" if pct < -5 else "Same"), pct


def f13_rebuild():
    """Summaries for the FUNDS page and a by-security index for OWN, rebuilt after new filings."""
    funds, own = [], {}
    listed = {str(f[3]) for f in F13_FUNDS}
    splits = f13_splits(_f13_json_path(p_) or {} for p_ in F13_DIR.glob("*.json") if p_.stem in listed)  # one file at a time: some are large
    if splits is not None:
        wjson(F13_DIR / "_splits.json", splits)
    for p_ in sorted(F13_DIR.glob("*.json")):
        if p_.name.startswith("_") or p_.stem not in listed:
            continue  # files left over from a fund whose SEC number was corrected
        r = _f13_json_path(p_)
        if not r:
            continue
        if r.get("error") or r.get("hold") is None:
            funds.append({k_: r.get(k_) for k_ in ("key", "name", "mgr", "cik", "error", "entity")})
            continue
        hold = [h for h in r["hold"] if not h["pc"]]
        prev = f13_prev(r, splits)
        tot = sum(h["value"] for h in hold) or 1
        new = sold = added = trimmed = 0
        cur_c = {h["cusip"] for h in hold}
        for h in hold:
            st, pct = _chg(h["shares"], prev.get(h["cusip"]) if prev is not None else 0, h["value"])
            if prev is None:
                st, pct = "", None
            new += st == "New"
            added += st == "Added"
            trimmed += st == "Trimmed"
            if h["shares"] or not h["value"]:  # bonds are not shares: they stay on the fund's own page
                own.setdefault(h["cusip"], []).append([r["key"], h["name"], h["value"], h["value"] / tot * 100, h["shares"], st, pct])
        if prev is not None:
            for h in r.get("prev") or []:
                if not h["pc"] and h["cusip"] not in cur_c:
                    sold += 1
                    if h["shares"]:
                        own.setdefault(h["cusip"], []).append([r["key"], h["name"], 0, 0, 0, "Sold all", -100.0])
        funds.append({"key": r["key"], "name": r["name"], "mgr": r["mgr"], "cik": r["cik"], "period": r.get("period"), "filed": r.get("filed"), "value": tot,
                      "n": len(hold), "top": [[h["cusip"], h["name"]] for h in hold[:3]], "new": new, "added": added, "trimmed": trimmed, "sold": sold})
    wjson(F13_DIR / "_summary.json", funds)
    wjson(F13_DIR / "_own.json", own)


def _f13_json(name):
    p_ = F13_DIR / name
    try:
        mt = p_.stat().st_mtime
    except OSError:
        return None
    hit = S.CACHE.get(("f13file", name))
    if hit and hit[1][0] == mt:
        return hit[1][1]
    v = json.loads(p_.read_text(encoding="utf-8"))
    S.CACHE[("f13file", name)] = (time.time(), (mt, v))
    return v


FUNDS_VIEWS = ["Funds", "Most bought", "Most sold"]


@fn("funds", "Big funds: what about 50 famous investors and hedge funds own, bought and sold (13F filings)", "FUNDS · FUNDS BERKSHIRE", ticker=False, group="Markets")
def funds(t="", a="", view="", **kw):
    if not has_identity():
        return sec_setup("FUNDS", "big funds")
    ar = args(a)
    summ = _f13_json("_summary.json")
    if not summ:
        return {"title": "FUNDS", "sub": "big funds", "blocks": [{"type": "text", "text": "The fund filings are still being read from the SEC. This takes a few minutes the first time. Check back shortly."}],
                "source": "SEC 13F filings"}
    cm, nm = _maps()
    keys = {f_["key"]: f_ for f_ in summ}
    if ar and ar[0] in keys:
        return _fund_page(keys[ar[0]], cm, nm)
    view = view if view in FUNDS_VIEWS else FUNDS_VIEWS[0]
    notes = ["Big investment managers must report their US stock holdings to the SEC every quarter (form 13F), up to 45 days after the quarter ends. "
             "So this shows what they owned then, not what they hold today, and it leaves out short bets and most non-US stocks."]
    if view == "Funds":
        rows = []
        for f_ in sorted([x for x in summ if not x.get("error") and x.get("value")], key=lambda x: -x["value"]):
            rows.append({"name": f_["name"], "mgr": f_["mgr"], "period": f_.get("period"), "value": f_["value"], "n": f_["n"],
                         "top": ", ".join(ticker_for(c_, n_, cm, nm) or n_.title()[:18] for c_, n_ in f_["top"]),
                         "moves": f"{f_['new']} new, {f_['added']} added, {f_['trimmed']} trimmed, {f_['sold']} sold out", "_cmd": f"FUNDS {f_['key']}"})
        bad = [f_["name"] for f_ in summ if f_.get("error")]
        if bad:
            notes.append("Not loaded: " + ", ".join(bad) + ".")
        seen_ = {f_["key"] for f_ in summ}
        waiting = [f[1] for f in F13_FUNDS if f[0] not in seen_]
        if waiting:
            notes.append(f"Still reading {len(waiting)} more fund filings from the SEC; they appear within about 10 minutes.")
        blocks = [table(rows, [("name", "Fund", "cmd"), ("mgr", "Who", "text"), ("period", "As of", "date"), ("value", "US stocks held", "big"), ("n", "Holdings", "num0"),
                               ("top", "Top 3", "text"), ("moves", "Last quarter", "text")], "Tracked funds (tap one)")]
    else:
        own = _f13_json("_own.json") or {}
        agg = []
        for cusip, lst in own.items():
            buys = [x for x in lst if x[5] in ("New", "Added")]
            sells = [x for x in lst if x[5] in ("Sold all", "Trimmed")]
            grp = buys if view == "Most bought" else sells
            if len(grp) < 2:
                continue
            tk = ticker_for(cusip, lst[0][1], cm, nm)
            agg.append({"t": tk or lst[0][1].title()[:24], "name": lst[0][1].title(), "n": len(grp), "who": ", ".join(keys.get(x[0], {}).get("name", x[0]) for x in grp[:4]) + (" and more" if len(grp) > 4 else ""),
                        "new": sum(1 for x in grp if x[5] in ("New", "Sold all")), "_cmd": f"{tk} OWN" if tk else ""})
        agg.sort(key=lambda r: (-r["n"], -r["new"]))
        blocks = [table(agg[:60], [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("n", "Funds", "num0"), ("new", "New / sold out" if view == "Most bought" else "Sold out", "num0"),
                                   ("who", "Who", "text")], view + " by the tracked funds last quarter")]
    return {"title": "FUNDS", "sub": "big funds (13F)", "tabs": [{"param": "view", "options": FUNDS_VIEWS, "current": view}], "notes": notes, "blocks": blocks,
            "next": ["IBUY", "SCREEN"], "source": "SEC EDGAR 13F-HR filings for about 50 well-known managers. Tickers matched from SEC data, some may be missing."}


def _fund_page(f_, cm, nm):
    rec = _f13_json(f"{f_['cik']}.json") or {}
    hold = [h for h in rec.get("hold") or [] if not h["pc"]]
    prev = {h["cusip"]: h for h in (rec.get("prev") or []) if not h["pc"]} if rec.get("prev") is not None else None
    before = f13_prev(rec, _f13_json("_splits.json"))
    tot = sum(h["value"] for h in hold) or 1
    rows = []
    for h in hold:
        st, pct = _chg(h["shares"], before.get(h["cusip"]) if prev is not None else 0, h["value"])
        if prev is None:
            st, pct = "", None
        bond = bool(h["value"] and not h["shares"])
        tk = cm.get(h["cusip"], "") if bond else ticker_for(h["cusip"], h["name"], cm, nm)
        rows.append({"t": tk or "-", "name": h["name"].title() + (" (bond)" if bond else ""), "value": h["value"], "w": h["value"] / tot * 100, "sh": h["shares"],
                     "st": st + (f" {pct:+.0f}%" if st in ("Added", "Trimmed") and pct is not None else ""), "_cmd": f"{tk} DES" if tk else ""})
    cur = {h["cusip"] for h in hold}
    sold = [{"t": ticker_for(c_, h["name"], cm, nm) or "-", "name": h["name"].title(), "value": h["value"]} for c_, h in (prev or {}).items() if c_ not in cur]
    sold.sort(key=lambda r: -r["value"])
    k = [kpi("US stocks held", tot, "big"), kpi("Holdings", len(hold), "num0"), kpi("Top 10 share", sum(r["w"] for r in rows[:10]), "pct1"),
         kpi("New buys", sum(1 for r in rows if r["st"].startswith("New")), "num0"), kpi("Sold out", len(sold), "num0")]
    blocks = [table(rows[:150], [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("value", "Value", "big"), ("w", "% of fund", "pct2"), ("sh", "Shares", "big"),
                                 ("st", "vs last quarter", "text")], "Holdings")]
    if sold:
        blocks.append(table(sold[:40], [("t", "Ticker", "text"), ("name", "Name", "text"), ("value", "Value a quarter earlier", "big")], "Sold out completely"))
    return {"title": "FUNDS", "sub": f"{f_['name']} · {f_['mgr']}", "kpis": k,
            "notes": [f"Holdings as of {rec.get('period')} (filed {rec.get('filed')}), compared with {rec.get('prev_period') or 'no earlier filing'}. Values are what the fund reported, "
                      "not today's prices."], "blocks": blocks, "next": ["FUNDS"], "source": f"SEC EDGAR 13F-HR, filer {rec.get('entity', '')}"}


@fn("own", "Which of the tracked big funds own this stock, and who bought or sold last quarter", "AAPL OWN")
def own_page(t="", a="", **kw):
    t = T(t)
    if not has_identity():
        return sec_setup(f"{t} OWN", "fund owners")
    own = _f13_json("_own.json")
    summ = _f13_json("_summary.json") or []
    if own is None:
        return {"title": f"{t} OWN", "sub": "fund owners", "ctx": t, "blocks": [{"type": "text", "text": "The fund filings are still being read from the SEC. Check back in a few minutes."}],
                "source": "SEC 13F filings"}
    cm, nm = _maps()
    names = {f_["key"]: (f_["name"], f_.get("mgr", "")) for f_ in summ}
    rows = []
    for cusip, lst in own.items():
        if ticker_for(cusip, lst[0][1], cm, nm) != t:
            continue
        for key, iname, val, w, sh, st, pct in lst:
            nm_, mgr = names.get(key, (key, ""))
            rows.append({"fund": nm_, "mgr": mgr, "value": val, "w": w, "sh": sh, "st": st + (f" {pct:+.0f}%" if st in ("Added", "Trimmed") and pct is not None else ""),
                         "_cmd": f"FUNDS {key}"})
    rows.sort(key=lambda r: -r["value"])
    holders = [r for r in rows if r["value"]]
    k = [kpi("Tracked funds holding it", len(holders), "num0"), kpi("Bought or added", sum(1 for r in rows if r["st"].startswith(("New", "Added"))), "num0"),
         kpi("Sold or trimmed", sum(1 for r in rows if r["st"].startswith(("Sold", "Trimmed"))), "num0"), kpi("Value held by them", sum(r["value"] for r in holders), "big")]
    return {"title": f"{t} OWN", "sub": "big fund owners", "ctx": t, "kpis": k,
            "notes": ["Only the roughly 50 famous funds tracked here, from their latest quarterly 13F filings (up to 45 days old when filed). "
                      "Index funds like Vanguard own almost everything and are left out on purpose."],
            "blocks": [table(rows, [("fund", "Fund", "cmd"), ("mgr", "Who", "text"), ("value", "Value", "big"), ("w", "% of their fund", "pct2"), ("sh", "Shares", "big"),
                                    ("st", "Last quarter", "text")], "Tracked funds")
                       if rows else {"type": "text", "text": f"None of the tracked funds reported owning {t} last quarter."}],
            "next": ["FUNDS", f"{t} INS", f"{t} HDS"], "source": "SEC EDGAR 13F-HR filings"}


# ---- DIFF: what changed in the 10-K risk factors vs last year
def _paras(text):
    out = []
    for p_ in re.split(r"\n\s*\n|\n", text or ""):
        p_ = re.sub(r"\s+", " ", p_).strip()
        if len(p_) >= 80:
            out.append(p_)
    return out


def _words(p_):
    return set(re.findall(r"[a-z]{3,}", p_.lower()))


@fn("diff", "What changed in a company's 10-K risk factors compared with the year before", "AAPL DIFF")
def diff(t="", a="", **kw):
    t = T(t)
    if not has_identity():
        return need_identity(f"{t} DIFF", "10-K changes", t)

    broke = []

    def risk_text(f):
        body = ""
        try:
            obj = f.obj()
            body = str(obj.risk_factors or "")
            if len(body) < 200:
                try:
                    body = str(obj["Item 1A"] or "") or body
                except Exception:
                    pass
        except Exception:
            broke.append(1)
        if len(body) < 200:
            try:
                full = f.text() or ""
                best = ""
                for m in re.finditer(r"item\s*1a\.?\s*[\-:]?\s*risk\s+factors", full, re.I):
                    end = re.search(r"item\s*1b\.?|item\s*1c\.?|item\s*2\.?\s*properties", full[m.end():], re.I)
                    chunk = full[m.end(): m.end() + (end.start() if end else 200000)]
                    if len(chunk) > len(best):
                        best = chunk
                if len(best) > len(body):
                    body = best
            except Exception:
                broke.append(1)
        return body

    def load():
        broke.clear()
        fl = company(t).get_filings(form="10-K")
        out = []
        for i in range(6):
            if len(out) == 2:
                break
            try:
                f = fl[i]
            except Exception:
                break
            if str(getattr(f, "form", "10-K")).upper() != "10-K":
                continue  # amendments (10-K/A) usually carry no risk factors
            body = risk_text(f)
            if len(body) >= 200:
                out.append([str(getattr(f, "filing_date", ""))[:10], body])
        if len(out) < 2 and broke:
            raise Half(out, 600)
        return out
    pair = cached(("diff10k2", t), 7 * 86400, load, disk=True, swr=30 * 86400)
    if len(pair) < 2 or not pair[0][1] or not pair[1][1]:
        return {"title": f"{t} DIFF", "sub": "10-K changes", "ctx": t, "blocks": [{"type": "text", "text": "Need two years of 10-K risk factors to compare, and they could not be found for this company."}],
                "source": "SEC EDGAR via edgartools"}
    new_p, old_p = _paras(pair[0][1]), _paras(pair[1][1])
    new_w, old_w = [_words(p_) for p_ in new_p], [_words(p_) for p_ in old_p]

    def best(ws, pool):
        b = 0.0
        for q in pool:
            u = len(ws | q)
            if u:
                b = max(b, len(ws & q) / u)
                if b >= 0.95:
                    break
        return b
    added, edited = [], 0
    for p_, ws in zip(new_p, new_w):
        s_ = best(ws, old_w)
        if s_ < 0.6:
            added.append(p_)
        elif s_ < 0.95:
            edited += 1
    removed = [p_ for p_, ws in zip(old_p, old_w) if best(ws, new_w) < 0.6]
    wn, wo = sum(len(p_.split()) for p_ in new_p), sum(len(p_.split()) for p_ in old_p)
    cut = lambda p_, n=600: p_ if len(p_) <= n else p_[:n].rsplit(" ", 1)[0] + "..."
    k = [kpi("New paragraphs", len(added), "num0"), kpi("Removed paragraphs", len(removed), "num0"), kpi("Reworded paragraphs", edited, "num0"),
         kpi("Length change", (wn / wo - 1) * 100 if wo else None, "spct1")]
    blocks = [table([{"p": cut(p_)} for p_ in added[:30]], [("p", f"New in the {pair[0][0]} 10-K", "text")], "Added this year")
              if added else {"type": "text", "text": "No brand-new risk paragraphs this year."}]
    if removed:
        blocks.append(table([{"p": cut(p_, 400)} for p_ in removed[:20]], [("p", f"In the {pair[1][0]} 10-K, gone now", "text")], "Removed this year"))
    return {"title": f"{t} DIFF", "sub": f"risk factors {pair[0][0]} vs {pair[1][0]}", "ctx": t, "kpis": k,
            "notes": ["Companies add a risk to their annual report when something starts to worry them, and drop it when it fades. New paragraphs are often the most telling part "
                      "of a 10-K. Wording matches are automatic, so small rewrites can show up as new."],
            "blocks": blocks, "next": [f"{t} TXT RISK", f"{t} CF 10-K", f"{t} SCORE"], "source": "SEC EDGAR 10-K filings via edgartools, Item 1A Risk factors"}


# ---- ETF: holdings from the fund's SEC N-PORT filing, and overlap between two funds
ETF_PROXY = {"SPY": "IVV", "SPLG": "IVV", "VOO": "VOO"}
ASSET_CAT = {"EC": "Stocks", "EP": "Preferred stock", "DBT": "Bonds", "STIV": "Cash and short-term", "RE": "Real estate", "LON": "Loans", "DE": "Derivatives",
             "DFE": "Derivatives", "DIR": "Derivatives", "DCO": "Derivatives", "DCR": "Derivatives", "ABS-MBS": "Mortgage bonds", "ABS-O": "Asset-backed bonds",
             "ABS-CBDO": "Asset-backed bonds", "ABS-APCP": "Asset-backed bonds", "COMM": "Commodities", "SN": "Structured notes", "OTHER": "Other"}


def mf_map():
    def load():
        j = sec_get("https://www.sec.gov/files/company_tickers_mf.json")
        return {r[3].upper(): [r[0], r[1]] for r in j["data"] if r[3]}
    return cached(("mfmap",), 7 * 86400, load, disk=True, swr=30 * 86400)


def nport_parse(xml):
    rows = []
    for blk in re.findall(r"<invstOrSec>(.*?)</invstOrSec>", xml or "", re.S):
        def g(tag):
            m = re.search(rf"<{tag}>(.*?)</{tag}>", blk, re.S)
            return m.group(1).strip() if m else ""
        isin = re.search(r'<isin value="([^"]+)"', blk)
        tk = re.search(r'<ticker value="([^"]+)"', blk)
        rows.append({"name": g("name") or g("title"), "cusip": g("cusip").upper(), "isin": isin.group(1) if isin else "", "tk": tk.group(1).upper() if tk else "",
                     "val": num(g("valUSD")) or 0, "w": num(g("pctVal")) or 0, "cat": g("assetCat") or g("assetConditional") or "OTHER"})
    rows.sort(key=lambda r: -r["w"])
    per = re.search(r"<repPdDate>(.*?)</repPdDate>", xml or "")
    net = re.search(r"<netAssets>(.*?)</netAssets>", xml or "")
    return {"rows": rows, "period": per.group(1) if per else "", "net": num(net.group(1)) if net else None}


def etf_holdings(t):
    def load():
        m = mf_map()
        src = t if t in m else ETF_PROXY.get(t)
        if not src or src not in m:
            return {"rows": [], "src": "", "period": "", "net": None}
        series = m[src][1]
        atom = sec_text(f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={series}&type=NPORT-P&dateb=&owner=include&count=10&output=atom") or ""
        href = re.findall(r"<filing-href>(.*?)</filing-href>", atom)
        if not href:
            raise Half({"rows": [], "src": src, "period": "", "net": None}, 3600)
        out = nport_parse(sec_text(href[0].rsplit("/", 1)[0] + "/primary_doc.xml"))
        every = out["rows"]
        out.update(src=src, n=len(every), mix={}, rows=every[:800], more=[[_etf_key(r), round(r["w"], 5)] for r in every[800:5000]])  # the small ones: only what the overlap needs
        for r in every:
            c_ = ASSET_CAT.get(r["cat"], "Other")
            out["mix"][c_] = out["mix"].get(c_, 0) + r["w"]
        return out
    return cached(("etfh2", t), 7 * 86400, load, disk=True, swr=30 * 86400)


def _etf_top10(t):
    try:
        th = yft(t).funds_data.top_holdings
        return [{"name": str(r.get("Name") or i), "tk": str(i).upper(), "cusip": "", "isin": "", "w": float(r.get("Holding Percent") or 0) * 100, "cat": "EC", "val": 0}
                for i, r in th.iterrows()]
    except Exception:
        return []


def fund_facts(t):
    """What somebody new needs to know about a fund: how big it is, what it costs, what it paid out, how it did, and what is in it."""
    i = info(t) or {}
    fee, part = num(i.get("netExpenseRatio")), num(i.get("annualReportExpenseRatio"))  # Yahoo gives the first in percent, the second as a fraction
    fee = fee if fee is not None else part * 100 if part is not None else None
    fee = fee if fee is not None and 0 <= fee <= 6 else None
    year = lambda k_: (lambda v: v * 100 if v is not None and -.9 < v < 3 else None)(num(i.get(k_)))
    born = num(i.get("fundInceptionDate"))

    def top():
        L = _etf_top10(t)
        if not L:
            raise RuntimeError("no holdings")
        return [{"t": r["tk"], "name": r["name"], "w": round(r["w"], 2)} for r in L[:10]]
    try:
        L = cached(("fundtop", t), 86400, top, disk=True, swr=14 * 86400)
    except Exception:
        L = []
    return {"size": num(i.get("totalAssets")), "fee": fee, "paid": year("yield") if year("yield") is not None else year("trailingAnnualDividendYield"), "y3": year("threeYearAverageReturn"), "y5": year("fiveYearAverageReturn"),
            "since": dt.datetime.fromtimestamp(born, dt.timezone.utc).year if born is not None and abs(born) < 4e9 else None, "kind": i.get("category") or "", "family": i.get("fundFamily") or "",
            "top": L, "sum": round(sum(r["w"] for r in L), 1) if len(L) >= 10 else None}


def fund_stats(f, room=True):
    """The same as short lines for the summary of a fund. room: is there space for what the fee means in dollars (a phone's small boxes have none)."""
    fee = f["fee"]
    cost = "" if not fee or not room else f", ${fee * 10:,.2f} per $1,000" if fee * 10 < 10 else f", ${fee * 10:,.0f} per $1,000"
    return [("Fund size", "$" + _big(f["size"]) if f["size"] else None), ("Yearly fee", None if fee is None else "none" if fee == 0 else f"{fee:.2f}%{cost}"),
            ("Dividend yield", f"{f['paid']:.1f}%" if f["paid"] else None), ("Yearly gain, 3y", f"{f['y3']:+.1f}%" if f["y3"] is not None else None),
            ("Yearly gain, 5y", f"{f['y5']:+.1f}%" if f["y5"] is not None else None), ("Kind", f["kind"] or None), ("Started", str(f["since"]) if f["since"] else None)]


def _etf_key(r):
    return r.get("isin") or r.get("cusip") or r.get("tk") or name_key(r.get("name"))


@fn("etf", "ETF look-through: what's inside a fund, and how much two funds overlap", "QQQ ETF · QQQ ETF VGT")
def etf(t="", a="", **kw):
    t = T(t)
    if not has_identity():
        return need_identity(f"{t} ETF", "ETF holdings", t)
    other = next((x for x in args(a) if x != t and TICKER_RE.fullmatch(x)), "")
    cm, nm = _maps()

    def get(x):
        h = etf_holdings(x)
        rows, top10 = h.get("rows") or [], False
        if not rows:
            rows, top10 = _etf_top10(x), True
        return h, rows, top10
    h1, r1, t1 = get(t)
    if not r1:
        raise ValueError(f"No holdings found for {t}. This page works for US-listed ETFs and mutual funds.")
    for r in r1:
        r["tk"] = r["tk"] or ticker_for(r["cusip"], r["name"], cm, nm)
    notes = []
    if h1.get("src") and h1["src"] != t:
        notes.append(f"{t} is an older trust that does not file holdings with the SEC, so this shows {h1['src']}, which tracks the same index.")
    if t1:
        notes.append(f"Only the top 10 holdings are available for {t}.")
    if not other:
        mix, n1 = h1.get("mix") or {}, max(h1.get("n") or 0, len(r1))
        if not mix:
            for r in r1:
                c_ = ASSET_CAT.get(r["cat"], "Other")
                mix[c_] = mix.get(c_, 0) + r["w"]
        k = [kpi("Holdings", n1 if not t1 else None, "num0"), kpi("Top 10 weight", sum(r["w"] for r in r1[:10]), "pct1"), kpi("Biggest holding", r1[0]["w"], "pct2"),
             kpi("Fund size", h1.get("net"), "big"), kpi("As of", h1.get("period") or "-", "text")]
        notes.append("Compare with another fund by typing both, like QQQ ETF VGT. A high overlap means owning both adds little diversification.")
        blocks = [form(t + " ETF {other}", [("other", "Compare with another fund", "")], "Compare"),
                  table([{"t": r["tk"] or "-", "name": r["name"], "w": r["w"], "val": r["val"] or None, "cat": ASSET_CAT.get(r["cat"], "Other"), "_cmd": f"{r['tk']} DES" if r["tk"] else ""}
                         for r in r1[:50]], [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("w", "Weight", "pct2"), ("val", "Value", "big"), ("cat", "Type", "text")],
                        f"Top {min(50, len(r1))} of {n1:,} holdings" if not t1 else "Top 10 holdings"),
                  chart([{"type": "pie", "labels": list(mix), "values": [round(v, 2) for v in mix.values()], "hole": 0.55, "textinfo": "label+percent"}], {}, 260, "What it holds")]
        return {"title": f"{t} ETF", "sub": "what's inside", "ctx": t, "kpis": k, "notes": notes, "blocks": blocks, "next": [f"{t} GP", f"{t} DIV"],
                "source": "SEC EDGAR form N-PORT (holdings are made public about 60 days after each quarter)" if not t1 else "Yahoo Finance top 10 holdings"}
    h2, r2, t2 = get(other)
    if not r2:
        raise ValueError(f"No holdings found for {other}.")
    for r in r2:
        r["tk"] = r["tk"] or ticker_for(r["cusip"], r["name"], cm, nm)
    m1 = {}
    for r in r1:
        m1[_etf_key(r)] = m1.get(_etf_key(r), 0) + r["w"]
    by_tk1 = {r["tk"]: _etf_key(r) for r in r1 if r["tk"]}
    common, ov = [], 0.0
    seen = set()
    for r in r2:
        key = _etf_key(r)
        k1 = key if key in m1 else by_tk1.get(r["tk"])
        if not k1 or k1 in seen:
            continue
        seen.add(k1)
        w1 = m1[k1]
        ov += min(w1, r["w"])
        common.append({"t": r["tk"] or "-", "name": r["name"], "w1": w1, "w2": r["w"], "min": min(w1, r["w"]), "_cmd": f"{r['tk']} DES" if r["tk"] else ""})
    names_ = len(common)
    small2 = {}
    for key, w in h2.get("more") or [] if not t2 else []:
        small2[key] = small2.get(key, 0) + w
    small1 = {}
    for key, w in h1.get("more") or [] if not t1 else []:
        small1[key] = small1.get(key, 0) + w
    big2 = {}
    for r in r2:
        big2[_etf_key(r)] = big2.get(_etf_key(r), 0) + r["w"]
    for key, w in small2.items():  # beyond the 800 biggest lines of either fund
        w1 = m1.get(key) or small1.get(key)
        if w1 and key not in seen:
            ov += min(w1, w)
            names_ += 1
    for key, w in small1.items():
        if key in big2 and key not in seen and key not in small2:
            ov += min(w, big2[key])
            names_ += 1
    n1, n2 = max(h1.get("n") or 0, len(r1)), max(h2.get("n") or 0, len(r2))
    if max(n1, n2) > 5000:
        notes.append("Only the 5,000 biggest holdings of each fund are compared, so the overlap is a rough minimum.")
    common.sort(key=lambda r: -r["min"])
    k = [kpi("Overlap by weight", min(ov, 100.0), "pct1"), kpi("Shared holdings", names_, "num0"), kpi(f"{t} holdings", n1 if not t1 else None, "num0"), kpi(f"{other} holdings", n2 if not t2 else None, "num0")]
    if t1 or t2:
        notes.append("One of these funds only has its top 10 holdings available, so the overlap is a rough minimum.")
    notes.append("Overlap adds up the smaller weight of every stock both funds own. Over 50% means they are largely the same bet; under 20% means they really are different.")
    return {"title": f"{t} ETF", "sub": f"overlap with {other}", "ctx": t, "kpis": k, "notes": notes,
            "blocks": [table(common[:60], [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("w1", f"in {t}", "pct2"), ("w2", f"in {other}", "pct2"), ("min", "Counts toward overlap", "pct2")],
                             "Shared holdings")],
            "next": [f"{t} ETF", f"{other} ETF"], "source": "SEC EDGAR form N-PORT holdings, matched by ISIN or CUSIP"}


# ---- IPO: new filings, recent pricings and estimated lock-up expirations (SEC daily index)
def ipo_day(day):
    def load():
        q = (day.month - 1) // 3 + 1
        txt_ = sec_text(f"https://www.sec.gov/Archives/edgar/daily-index/{day.year}/QTR{q}/form.{day:%Y%m%d}.idx")
        out = []
        for line in (txt_ or "").splitlines():
            if not (line.startswith("S-1 ") or line.startswith("F-1 ") or line.startswith("424B4 ")):
                continue
            p = re.split(r"\s{2,}", line.strip())
            if len(p) >= 4 and p[2].strip().isdigit():
                out.append([p[0].strip(), p[1].strip(), int(p[2]), day.isoformat()])
        return out
    old = day < dt.date.today() - dt.timedelta(days=3)
    return cached(("ipoday", day.isoformat()), 400 * 86400 if old else 3 * 3600, load, disk=True)


IPO_WINDOW = 230


def ipo_update(budget=60):
    """Background: read the SEC daily index for the last ~230 days, newest first, a few days per run."""
    if not has_identity():
        return
    t0 = time.time()
    today = dt.date.today()
    for back in range(IPO_WINDOW):
        if time.time() - t0 > budget:
            return
        day = today - dt.timedelta(days=back)
        if day.weekday() >= 5:
            continue
        if back > 3 and cache_peek(("ipoday", day.isoformat())) is not None:
            continue
        try:
            ipo_day(day)
        except Exception as e:
            loop_log(f"ipo {day}", e)


IPO_VIEWS = ["Recently priced", "Lock-ups ending", "New filings"]


@fn("ipo", "IPO calendar: new filings, recent IPOs and estimated lock-up expirations", "IPO", ticker=False, group="Markets")
def ipo(t="", a="", view="", **kw):
    if not has_identity():
        return sec_setup("IPO", "IPO calendar")
    view = view if view in IPO_VIEWS else IPO_VIEWS[0]
    today = dt.date.today()
    days, have = [], 0
    for back in range(IPO_WINDOW):
        day = today - dt.timedelta(days=back)
        if day.weekday() >= 5:
            continue
        days.append(day)
        rows_ = cache_peek(("ipoday", day.isoformat()))
        if rows_ is None and back <= 7 and not hosted():
            try:
                rows_ = ipo_day(day)
            except Exception:
                rows_ = None
        if rows_ is not None:
            have += 1
    co = {}
    for day in days:
        for form_, name, cik, d_ in cache_peek(("ipoday", day.isoformat())) or []:
            c_ = co.setdefault(cik, {"name": name, "reg": None, "priced": None})
            if form_ in ("S-1", "F-1"):
                c_["reg"] = min(c_["reg"] or d_, d_)
            elif form_ == "424B4":
                c_["priced"] = max(c_["priced"] or d_, d_)
    try:
        _, c2t = sec_tickers()
    except Exception:
        c2t = {}
    rows = []
    for cik, c_ in co.items():
        spac = "SPAC" if re.search(r"\bACQUISITION\b|\bSPAC\b", c_["name"].upper()) else ""
        tk = c2t.get(cik, "")
        if view == "Recently priced":
            if c_["priced"] and c_["reg"] and c_["reg"] <= c_["priced"] and c_["priced"] >= ago(90):
                lu = (dt.date.fromisoformat(c_["priced"]) + dt.timedelta(days=180)).isoformat()
                rows.append({"d": c_["priced"], "name": c_["name"].title(), "t": tk, "kind": spac, "lu": lu, "_cmd": f"{tk} DES" if tk else ""})
        elif view == "Lock-ups ending":
            if c_["priced"] and c_["reg"] and c_["reg"] <= c_["priced"]:
                lu = (dt.date.fromisoformat(c_["priced"]) + dt.timedelta(days=180))
                if today - dt.timedelta(days=21) <= lu <= today + dt.timedelta(days=45):
                    rows.append({"d": lu.isoformat(), "name": c_["name"].title(), "t": tk, "kind": spac, "lu": c_["priced"], "_cmd": f"{tk} GP 6M" if tk else ""})
        else:
            if c_["reg"] and c_["reg"] >= ago(45) and not c_["priced"]:
                rows.append({"d": c_["reg"], "name": c_["name"].title(), "t": tk, "kind": spac, "lu": "", "_cmd": f"{tk} DES" if tk else ""})
    rows.sort(key=lambda r: r["d"], reverse=view != "Lock-ups ending")
    notes = {"Recently priced": "Companies that filed to go public and then priced their shares in the last 90 days. The lock-up date is an estimate: insiders usually cannot sell for "
                                "about 180 days after the IPO, but the exact date is in each company's prospectus.",
             "Lock-ups ending": "Estimated dates when early investors and employees are first allowed to sell (about 180 days after pricing). Prices often wobble around these dates. "
                                "Check the prospectus for the exact terms.",
             "New filings": "Companies that filed to go public (S-1 or F-1) in the last 45 days and have not priced yet. Many take months, and some never list."}[view]
    n_ = [notes]
    if have < len(days):
        n_.append(f"Still reading SEC filings: {have} of {len(days)} business days loaded. Lock-ups need the full window.")
    n_.append("Some rows are follow-on offerings or SPACs (marked) rather than classic IPOs.")
    col_d = {"Recently priced": "Priced", "Lock-ups ending": "Lock-up ends (est.)", "New filings": "Filed"}[view]
    col_lu = {"Recently priced": "Lock-up ends (est.)", "Lock-ups ending": "Priced", "New filings": ""}[view]
    cols = [("d", col_d, "date"), ("name", "Company", "text"), ("t", "Ticker", "cmd"), ("kind", "", "text")] + ([("lu", col_lu, "date")] if col_lu else [])
    return {"title": "IPO", "sub": "IPO calendar", "tabs": [{"param": "view", "options": IPO_VIEWS, "current": view}], "notes": n_,
            "blocks": [table(rows[:120], cols, view) if rows else {"type": "text", "text": "Nothing in this view yet."}],
            "next": ["CAL", "FEED"], "source": "SEC EDGAR daily filing index: S-1 and F-1 registrations, 424B4 final prospectuses. Lock-up dates estimated."}


_BG = {}


def bg_job(name, fn_, every):
    """Run fn_ in its own thread at most once per `every` seconds, never two at once."""
    st = _BG.setdefault(name, {"busy": False, "last": 0})
    if st["busy"] or time.time() - st["last"] < every:
        return
    st["busy"], st["last"] = True, time.time()

    def go():
        try:
            fn_()
        except Exception as e:
            loop_log(name, e)
        finally:
            st["busy"] = False
    threading.Thread(target=go, daemon=True).start()


def research_jobs():
    """Hosted site: keep the slow SEC and Yahoo collections fresh in the background."""
    bg_job("f13", lambda: f13_update(90), 600)
    bg_job("ipo", lambda: ipo_update(60), 900)
    if not yahoo_resting():
        bg_job("div", lambda: div_fill(40), 300)
    bg_job("cusip", cusip_map, 6 * 3600)



# ------------------------------------------------------------------ PAPER: paper trading with $100,000 of pretend money, plus a leaderboard
PAPER_START = 100000.0
PAPER_SIZES = (300, 1000, 5000, 25000, 100000)  # start amounts to pick with one tap. Any whole amount between the two below works as well
PAPER_LEAST, PAPER_MOST = 100, 1000000
PAPER_MAX_POS = 50
PAPER_MAX_OPEN = 20
PAPER_MIN_TRADES = 3  # trades before someone shows on the leaderboard
PAPER_MIN_DAYS = 7  # days since the account started (or was last reset) before it is ranked
PAPER_MIN_TICKERS = 3  # different stocks traded before it is ranked
PAPER_HOLIDAYS = {  # NYSE full-day closures
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"}
PAPER_EARLY = {"2026-11-27", "2026-12-24", "2027-11-26"}  # closes at 1:00 pm Eastern
NAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")


def et_now():
    from zoneinfo import ZoneInfo
    return dt.datetime.now(ZoneInfo("America/New_York"))


def market_open(now=None):
    """Regular US session: 9:30 to 4:00 pm Eastern on trading days (1:00 pm on early-close days)."""
    now = now or et_now()
    d = now.date().isoformat()
    if now.weekday() >= 5 or d in PAPER_HOLIDAYS:
        return False
    close = (13, 0) if d in PAPER_EARLY else (16, 0)
    return (9, 30) <= (now.hour, now.minute) < close


def _trading_day(d):
    return d.weekday() < 5 and d.isoformat() not in PAPER_HOLIDAYS


def fut_day(t):
    """The trading day a moment belongs to for futures: it starts at 6 pm New York the evening before. A stock holiday counts to the next day, as at the exchange."""
    d = (t + dt.timedelta(hours=6)).date()
    while not _trading_day(d):
        d += dt.timedelta(days=1)
    return d


def market_session(now=None):
    """Which US stock session it is (Eastern time): open, pre (4:00 to 9:30), post (close to 8 pm; 5 pm on early-close days),
    overnight (8 pm to 4 am on the nights before a trading day, Sunday to Thursday), or closed (weekends, holidays, Friday night)."""
    now = now or et_now()
    d, hm = now.date(), (now.hour, now.minute)
    if _trading_day(d):
        early = d.isoformat() in PAPER_EARLY
        close = (13, 0) if early else (16, 0)
        if (9, 30) <= hm < close:
            return "open"
        if (4, 0) <= hm < (9, 30):
            return "pre"
        if close <= hm < ((17, 0) if early else (20, 0)):
            return "post"
        if hm < (4, 0):
            return "overnight"
    elif hm < (4, 0):
        return "closed"
    if hm >= (20, 0) and _trading_day(d + dt.timedelta(days=1)):
        return "overnight"
    return "closed"


def session_clock(now=None):
    """(when the current session ends, when stocks next open), in seconds. Holidays and early closes counted."""
    now = now or et_now()
    cur, end, op = market_session(now), None, None
    for i in range(0, 8):
        d_ = now.date() + dt.timedelta(days=i)
        for h_, m_ in ((0, 0), (4, 0), (9, 30), (13, 0), (16, 0), (17, 0), (20, 0)):
            at = now.replace(year=d_.year, month=d_.month, day=d_.day, hour=h_, minute=m_, second=0, microsecond=0)
            if at <= now:
                continue
            s_ = market_session(at)
            if end is None and s_ != cur:
                end = at.timestamp()
            if op is None and s_ == "open" and (h_, m_) == (9, 30):
                op = at.timestamp()
            if end and op:
                return int(end), int(op)
    return int(end or 0), int(op or 0)


def next_open_text(now=None):
    now = now or et_now()
    d = now.date()
    if market_open(now):
        return "now"
    for i in range(0, 10):
        day = (now + dt.timedelta(days=i)).date()
        if day.weekday() < 5 and day.isoformat() not in PAPER_HOLIDAYS and (i > 0 or (now.hour, now.minute) < (9, 30)):
            d = day
            break
    return ("today" if d == now.date() else f"{d:%A %b} {d.day}") + " at 9:30 am Eastern"


def glock_path(name):
    return DATA / f".{name}.lock"


@_ctx.contextmanager
def glock(name):
    """A site-wide lock (all workers), for files shared by every user."""
    try:
        import fcntl
    except ImportError:
        with S.LOCK:
            yield
        return
    with open(glock_path(name), "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        was, _CHANGING.on = getattr(_CHANGING, "on", False), name in SHARED_LOCKS
        try:
            yield
        finally:
            _CHANGING.on = was
            fcntl.flock(fh, fcntl.LOCK_UN)


# Members' shared things. A file of these that cannot be read counts as empty when a page is shown, but never when it is about to be written again:
# one unreadable moment would then wipe what everybody else has there.
SHARED_LOCKS = {"ideas", "paper_names", "paper_share", "shared_lists", "banned", "discord_links", "word_filter"}
_CHANGING = threading.local()


def shared_read(name, default):
    try:
        v = json.loads((DATA / name).read_text(encoding="utf-8"))
        if default is not None and type(v) is not type(default):
            raise ValueError("not what belongs there")
        return v
    except FileNotFoundError:
        return default
    except Exception as e:
        if getattr(_CHANGING, "on", False):
            loop_log(f"shared file {name}", RuntimeError(type(e).__name__))
            raise RuntimeError("A file on the server cannot be read right now, so nothing was changed. Try again in a few minutes.") from None
        return default


def paper_file(u=None):
    return (DATA / "users" / u / "paper.json") if u else (udir() / "paper.json")


def paper_new(start=PAPER_START):
    return {"cash": float(start), "start": float(start), "created": dt.datetime.now().isoformat(timespec="seconds"), "pos": {}, "orders": [], "trades": [],
            "hist": [], "resets": 0, "next_id": 1}


def paper_read(u=None):
    if not u:  # one's own: it may be saved again after this
        return own_read(paper_file(), None)
    try:
        return json.loads(paper_file(u).read_text(encoding="utf-8"))
    except Exception:
        return None


def paper_ok_ticker(t):
    """US stocks and ETFs only: no crypto, futures, currencies, indexes or foreign listings."""
    if not t or any(c in t for c in "^=/&") or re.search(r"-(USD|USDT|EUR|GBP|BTC|ETH)$", t) or re.search(r"\.[A-Z]{1,3}$", t):
        return False
    return bool(re.match(r"^[A-Z]{1,5}(-[A-Z])?$", t))


def paper_price(t):
    return cached(("lastpx", t), 30, lambda: last_price(t))


def paper_prices(tickers):
    """Prices for several stocks at the same time. One after another, ten holdings meant ten waits in a row. Leaves out any that fail."""
    ts = [t_ for t_ in dict.fromkeys(tickers) if t_]
    now, out, slow = time.time(), {}, []
    for t_ in ts:
        h = S.CACHE.get(("lastpx", t_))
        if h and now - h[0] < 30:
            out[t_] = paper_price(t_)
        else:
            slow.append(t_)

    def one(t_):
        try:
            return paper_price(t_)
        except Exception:
            return None
    if len(slow) == 1:
        out[slow[0]] = one(slow[0])
    elif slow:
        import contextvars
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(8, len(slow))) as ex:
            jobs = [(t_, ex.submit(contextvars.copy_context().run, one, t_)) for t_ in slow]
            for t_, j in jobs:
                out[t_] = j.result()
    return {t_: v for t_, v in out.items() if v is not None}


def paper_value(p, px=None):
    px = px or {}
    pos_v = sum(v["sh"] * (px.get(t_) or v["cost"]) for t_, v in p["pos"].items())
    return p["cash"] + pos_v


def paper_size(p):
    """The block where people pick what they start with (static/x/pstart.js)."""
    return {"type": "x", "x": "pstart", "start": p["start"], "n": len(p["trades"]) + len(p["orders"]), "sizes": list(PAPER_SIZES), "least": PAPER_LEAST, "most": PAPER_MOST}


def paper_part(x):
    """Shares to four places, rounded down, so an amount of money never buys more than it can pay for."""
    return math.floor(x * 10000 + 1e-6) / 10000


def paper_when(ts):
    """A saved time in words: Dec 23, 9:14 pm."""
    a_ = dt.datetime.fromisoformat(ts)
    return f"{a_:%b} {a_.day}, {a_.hour % 12 or 12}:{a_:%M} {'am' if a_.hour < 12 else 'pm'}"


def paper_n(x):
    """A number of shares the way people write it: 3, 0.2659, 1,250."""
    t_ = f"{x:,.4f}"
    return t_.rstrip("0").rstrip(".")


def paper_reserved(p):
    """Cash set aside for open buy orders, so you cannot spend it twice."""
    return sum(o.get("usd") or o["sh"] * (o.get("limit") or o.get("ref") or 0) for o in p["orders"] if o["side"] == "BUY")


def paper_fill(p, o, price):
    """Apply one fill. Returns an error string if it cannot fill (not enough cash or shares)."""
    t_, sh = o["t"], o["sh"]
    if o["side"] == "BUY":
        cost = sh * price
        others = paper_reserved({"orders": [x for x in p["orders"] if x is not o]})
        if cost > p["cash"] - others + 1e-6:
            return f"Not enough cash: {paper_n(sh)} {t_} at {price:,.2f} costs {cost:,.2f}, you have {p['cash'] - others:,.2f} free."
        if t_ not in p["pos"] and len(p["pos"]) >= PAPER_MAX_POS:
            return f"You can hold up to {PAPER_MAX_POS} different stocks."
        cur = p["pos"].get(t_, {"sh": 0, "cost": 0.0})
        tot = round(cur["sh"] + sh, 4)
        p["pos"][t_] = {"sh": tot, "cost": (cur["sh"] * cur["cost"] + cost) / tot}
        p["cash"] -= cost
    else:
        cur = p["pos"].get(t_)
        if not cur or cur["sh"] < sh:
            return f"You only own {paper_n(cur['sh'] if cur else 0)} {t_}."
        p["cash"] += sh * price
        realized = (price - cur["cost"]) * sh
        cur["sh"] = round(cur["sh"] - sh, 4)
        if cur["sh"] <= 0:
            p["pos"].pop(t_)
        o["realized"] = realized
    o["fill"] = price
    p["trades"].append({"ts": dt.datetime.now().isoformat(timespec="seconds"), "side": o["side"], "t": t_, "sh": sh, "px": price,
                        "value": sh * price, "type": "Limit" if o.get("limit") else "Market", "realized": o.get("realized")})
    p["trades"] = p["trades"][-500:]
    return ""


def paper_try_orders(p, px, now=None):
    """Fill queued market orders and any limit orders whose price was reached. Only during market hours."""
    if not market_open(now):
        return []
    done, keep = [], []
    et = et_now()
    soon_ = p.get("split_ck", "")[:10] < et.date().isoformat() and (et.hour, et.minute) < (9, 40)  # today's splits are still being looked up
    for o in p["orders"]:
        if soon_ and et_day(o["ts"]) < et.date().isoformat():
            keep.append(o)
            continue
        price = px.get(o["t"])
        if o.get("at_open"):
            # Placed while the market was closed: wait for the first minute to print, then use today's opening price,
            # never yesterday's close. A limit order that the opening price does not reach goes on as a normal one.
            if (et.hour, et.minute) < (9, 31):
                keep.append(o)
                continue
            op_ = paper_open_price(o["t"], et.date().isoformat())
            if not op_:
                keep.append(o)
                continue
            price = op_
            o.pop("at_open")
        if not price:
            keep.append(o)
            continue
        hit = o.get("limit") is None or (price <= o["limit"] if o["side"] == "BUY" else price >= o["limit"])
        if not hit:
            keep.append(o)
            continue
        if o.get("usd"):  # an amount of money: how many shares that is follows from the price it gets
            o["sh"] = paper_part(o["usd"] / price)
            if o["side"] == "SELL":
                o["sh"] = min(o["sh"], p["pos"].get(o["t"], {}).get("sh", 0))
        err = paper_fill(p, o, price) if o["sh"] > 0 else f"{o['t']} costs more than that for the smallest part of a share."
        if err:
            o["status"] = "Canceled: " + err
        done.append(o)
    p["orders"] = [o for o in p["orders"] if o not in done]
    return done


def paper_open_price(t, day):
    """Today's opening price (first one-minute bar dated today, New York time), or None until it exists."""
    def load():
        h = yft(t).history(period="1d", interval="1m")
        if h is None or h.empty:
            return None
        idx = h.index.tz_convert("America/New_York") if getattr(h.index, "tz", None) is not None else h.index
        h = h[[d.date().isoformat() == day for d in idx]]
        return float(h["Open"].iloc[0]) if len(h) else None
    try:
        v = cached(("paperopen", t, day), 3600, load)
        if v is None:
            S.CACHE.pop(("paperopen", t, day), None)
        return v
    except Exception:
        return None


def first_minute():
    """The minute after the bell, when Yahoo's last price can still be yesterday's close."""
    n_ = et_now()
    return market_open() and (n_.hour, n_.minute) == (9, 30)


def et_day(ts):
    """The New York day of a time that this server wrote down."""
    from zoneinfo import ZoneInfo
    return dt.datetime.fromisoformat(ts).astimezone(ZoneInfo("America/New_York")).date().isoformat()


_PSPLIT = {"slot": "", "v": {}}


def paper_split_list(names, slot):
    """{ticker: [[day, ratio]]} for the splits of the last three months, asked from Yahoo in a few requests for everybody together, once per slot
    (a part of the day: a copy from yesterday would miss today's split). Only the background job asks. None for a ticker that did not come back."""
    if _PSPLIT["slot"] != slot:
        _PSPLIT.update(slot=slot, v={})
    out = _PSPLIT["v"]
    new = sorted(set(names) - set(out))
    for i in range(0, len(new), 100):
        part = new[i:i + 100]
        df = _yf().download(part, period="3mo", interval="1d", auto_adjust=False, actions=True, progress=False, threads=True, group_by="ticker")
        for t_ in part:
            out[t_] = None
            try:
                x = (df[t_] if isinstance(df.columns, pd.MultiIndex) else df).dropna(subset=["Close"])
                if len(x):
                    out[t_] = [[f"{d:%Y-%m-%d}", float(r)] for d, r in x["Stock Splits"].items() if r and r > 0 and r != 1] if "Stock Splits" in x else []
            except KeyError:
                pass
    return out


def paper_split(p, t, d, r, today):
    """One split for one account. It only touches shares held before the day of the split; the trades themselves stay as they were made.
    Walks back from today's holding to what was held that morning, multiplies that, and goes through the later trades again.
    Returns a sentence for the account's history, or None when nothing was held."""
    late = [x for x in p["trades"] if x["t"] == t and et_day(x["ts"]) >= d]
    if len(p["trades"]) >= 500 and et_day(p["trades"][0]["ts"]) >= d:
        return None  # the old trades are gone from the file, so nobody can tell
    cur = p["pos"].get(t) or {}
    q, c = cur.get("sh", 0), cur.get("cost")
    for x in reversed(late):
        if x["side"] == "SELL":
            if c is None and x.get("realized") is not None:
                c = x["px"] - x["realized"] / x["sh"]
            q += x["sh"]
        else:
            was = q
            q = max(0, q - x["sh"])
            c = (c * was - x["sh"] * x["px"]) / q if q > 1e-6 and c is not None else None
    if q <= 1e-6 or c is None:
        return None
    before, extra = q, q * (r - 1)
    q, c, back = q * r, c / r, 0.0
    for x in late:
        if x["side"] == "BUY":
            c = (c * q + x["sh"] * x["px"]) / (q + x["sh"])
            q += x["sh"]
        else:
            n_ = min(q, x["sh"])
            back += (x["sh"] - n_) * x["px"]  # sold more than there was: only possible after a missed reverse split
            x["realized"] = (x["px"] - c) * n_
            q -= n_
    p["cash"] -= back
    if q > 1e-6:
        p["pos"][t] = {**cur, "sh": round(q, 4), "cost": c}
    else:
        p["pos"].pop(t, None)
    f = lambda v: f"{round(v, 4):,g}" if v < 1e6 else f"{v:,.0f}"
    words = (f"{t} split {r:g} for 1" if r >= 1 else f"{t} joined every {1 / r:g} shares into 1") + f" on {d}. Your {f(before)} shares became {f(before * r)}."
    if today > d:
        try:  # the value line of the days in between
            px = closes([t], "1y")[t].dropna()
            for h in p.get("hist", []):
                if d <= h[0] < today:
                    h[1] = round(h[1] + extra * float(px[px.index <= h[0]].iloc[-1]), 2)
        except Exception as e:
            loop_log("paper split history", e)
        words += f" We missed it at first and put it right on {today}: until then your account showed too {'little' if r > 1 else 'much'}."
        if back > 0.005:
            words += f" You had sold more shares than there were, so ${back:,.2f} was taken back."
    return words


def paper_splits(p, today, splits):
    """Apply every split since the account was opened that is not in p["splits"] yet. Orders from before the split change with it."""
    done = []
    for t_ in sorted({x["t"] for x in p["trades"]} | set(p["pos"]) | {o["t"] for o in p["orders"]}):
        for d, r in sorted(splits.get(t_) or []):
            if not p.get("created", today)[:10] <= d <= today or any(x[0] == d and x[1] == t_ for x in p.get("splits", [])):
                continue
            words = paper_split(p, t_, d, r, today)
            old = [o for o in p["orders"] if o["t"] == t_ and et_day(o["ts"]) < d]
            for o in old:
                o["sh"] = paper_part(o["sh"] * r)
                for k_ in ("limit", "ref"):
                    if o.get(k_):
                        o[k_] = o[k_] / r
            p["orders"] = [o for o in p["orders"] if o["sh"] > 0]
            if words or old:
                p.setdefault("splits", []).append([d, t_, r])  # the memory: never twice
                p.setdefault("log", []).append([today, words or f"{t_} split on {d}. Your open order was changed to match."])
                done.append(t_)
    return done


def paper_names():
    return shared_read("paper_names.json", {})


# Who may see a paper account. Nobody but its owner, until the owner says otherwise. A public name alone (for ideas and shared lists) shows nothing of it.
SHARE = {"NOBODY": 0, "RETURN": 1, "STOCKS": 2}  # 1: name and return on the leaderboard, 2: which stocks and their share of the account too


def paper_shares():
    return shared_read("paper_share.json", {})


def paper_share(u=None):
    v = paper_shares().get(u or uid() or "local", 0)
    return v if v in (1, 2) else 0


def paper_ready(p):
    """Old and busy enough to be ranked."""
    try:
        age = (dt.datetime.now() - dt.datetime.fromisoformat(p["created"])).days
    except Exception:
        age = 999
    return age >= PAPER_MIN_DAYS and len(p.get("trades", [])) >= PAPER_MIN_TRADES and len({x["t"] for x in p.get("trades", [])}) >= PAPER_MIN_TICKERS


PAPER_WAIT = f"once you have traded {PAPER_MIN_TICKERS} different stocks and the account is {PAPER_MIN_DAYS} days old"


def share_words(p=None):
    """One plain sentence: who can see this person's paper account right now."""
    lv = paper_share()
    if not lv:
        return "Only you can see your paper account."
    p = p or paper_read() or {}
    return (f"On the leaderboard as {my_name()}: others see your return" + (" and your stocks." if lv == 2 else ", not your stocks.")
            + ("" if p.get("created") and paper_ready(p) else f" You show up {PAPER_WAIT}."))


def paper_set_share(ar, raw=""):
    """PAPER SHOW NOBODY, PAPER SHOW RETURN [public name], PAPER SHOW STOCKS [public name]"""
    lv, me = SHARE.get(ar[1] if len(ar) > 1 else ""), uid() or "local"
    if lv is None:
        raise ValueError("Type PAPER SHOW NOBODY, PAPER SHOW RETURN or PAPER SHOW STOCKS.")
    if lv:
        no_banned()
        if len(ar) > 2:
            typed = str(raw or "").split()
            paper_set_name(ar[2], "NAME " + (typed[2] if len(typed) > 2 and typed[2].upper() == ar[2] else ar[2]))
        if not my_name():
            raise ValueError("Pick a public name first.")
    with glock("paper_share"):
        d = paper_shares()
        d.pop(me, None)
        if lv:
            d[me] = lv
        wjson(DATA / "paper_share.json", d)
    if not lv:
        return "Only you can see your paper account now."
    _bg(("paper board",), paper_board_rebuild)
    p = paper_read() or {}
    return "You are on the leaderboard now." if p.get("created") and paper_ready(p) else f"Saved. You show up on the leaderboard {PAPER_WAIT}."


@fn("paper", "Paper trading: practice with $100,000 of pretend money, or with the amount you would really have", "PAPER · PAPER BUY AAPL 10 · PAPER BUY AAPL $50 · PAPER BUY AAPL 10 180 (limit) · PAPER SELL AAPL ALL · PAPER CANCEL 3 · PAPER SHOW NOBODY (or RETURN, or STOCKS)",
    ticker=False, group="Portfolio")
def paper(t="", a="", view="", raw="", **kw):
    if hosted() and not uid():
        raise ValueError("Sign in to paper trade.")
    ar = args(a)
    msg = ""
    if ar and ar[0] in ("BUY", "SELL", "CANCEL", "RESET", "NAME", "SHOW"):
        msg = paper_cmd(ar, raw)
    p = paper_read() or paper_new()
    held = list(p["pos"])
    px = paper_prices(set(held) | {o["t"] for o in p["orders"]})
    if p["orders"] and market_open():
        with ulock("paper"):
            p = paper_read() or p
            filled = paper_try_orders(p, px)
            if filled:
                wjson(paper_file(), p)
                msg = (msg + " " if msg else "") + " ".join(
                    (f"Filled: {o['side'].lower()} {paper_n(o['sh'])} {o['t']} at {o['fill']:,.2f}." if not o.get("status") else f"Order {o['id']} {o['status']}") for o in filled)
    val = paper_value(p, px)
    ret = (val / p["start"] - 1) * 100
    day = 0.0
    rows = []
    for t_, v in sorted(p["pos"].items(), key=lambda kv: -(kv[1]["sh"] * (px.get(kv[0]) or kv[1]["cost"]))):
        price = px.get(t_)
        mv = v["sh"] * (price or v["cost"])
        rows.append({"t": t_, "sh": v["sh"], "cost": v["cost"], "px": price, "mv": mv, "w": mv / val * 100 if val else None,
                     "pnl": (price - v["cost"]) * v["sh"] if price else None, "pnlp": (price / v["cost"] - 1) * 100 if price and v["cost"] else None,
                     "_cmd": f"{t_} GP", "sell": f"sell all|PAPER SELL {t_} ALL"})
    names = paper_names()
    me = next((n_ for n_, u_ in names.items() if u_ == (uid() or "local")), None)
    k = [kpi("Account value", val, "money"), kpi("Return since start", ret, "spct1"), kpi("Cash", p["cash"], "money"),
         kpi("Invested", val - p["cash"], "money"), kpi("Trades", len(p["trades"]), "num0")]
    rank = None
    board = _paper_board_read()
    if me and board:
        rank = next((i + 1 for i, r in enumerate(board.get("rows", [])) if r["name"] == me), None)
    if rank:
        k.append(kpi("Leaderboard rank", f"#{rank} of {len(board['rows'])}", "text"))
    is_open = market_open()
    notes = []
    if msg:
        notes.append(msg)
    notes.append(("The market is open: market orders fill right away at the current price." if is_open else
                  f"The market is closed. Orders you place now fill when it opens ({next_open_text()}), at the price then.")
                 + " Prices can be a few minutes behind. No fees, no shorting, no borrowing. Dividends are not paid in.")
    if not p["trades"]:
        notes.append(f"New here? You have ${p['start']:,.0f} of pretend money. Buy a stock and watch how it does. "
                     "Nothing here is real money and nothing is advice.")
    buy = form("PAPER BUY {ticker} {shares} {limit}", [("ticker", "Ticker", ""), ("shares", "Shares, or dollars like $50", ""), ("limit", "Limit price (optional)", "")], "Buy", "Buy")
    sell = form("PAPER SELL {ticker} {shares} {limit}", [("ticker", "Ticker", ""), ("shares", "Shares, dollars or ALL", ""), ("limit", "Limit price (optional)", "")], "Sell", "Sell")
    blocks = [{"type": "share", "level": paper_share(), "text": share_words(p)}, grid(buy, sell)]
    some = lambda rows_: "num0" if all(r_["sh"] == int(r_["sh"]) for r_ in rows_) else "num4"
    blocks.append(table(rows, [("t", "Ticker", "cmd"), ("sh", "Shares", some(rows)), ("cost", "Avg cost", "num2"), ("px", "Price", "num2"), ("mv", "Value", "money"),
                               ("w", "Weight %", "num1"), ("pnl", "P&L", "smoney"), ("pnlp", "P&L %", "spct1"), ("sell", "", "cmdbtn")], "Holdings")
                  if rows else {"type": "text", "title": "Holdings", "text": f"No stocks yet. All ${p['cash']:,.2f} is cash."})
    if p["orders"]:
        orows = [{"id": o["id"], "side": o["side"].title(), "t": o["t"], "sh": o["sh"], "type": f"Limit {o['limit']:,.2f}" if o.get("limit") else f"${o['usd']:,.2f} at the open" if o.get("usd") else "Market (at the open)",
                  "px": px.get(o["t"]), "ts": paper_when(o["ts"]), "x": f"cancel|PAPER CANCEL {o['id']}"} for o in p["orders"]]
        blocks.append(table(orows, [("id", "#", "num0"), ("side", "Side", "text"), ("t", "Ticker", "text"), ("sh", "Shares", some(orows)), ("type", "Order", "text"),
                                    ("px", "Price now", "num2"), ("ts", "Placed", "text"), ("x", "", "cmdbtn")], "Open orders"))
    if p["trades"]:
        trows = [{"ts": paper_when(x["ts"]), "side": x["side"].title(), "t": x["t"], "sh": x["sh"], "px": x["px"], "value": x["value"], "r": x.get("realized")}
                 for x in reversed(p["trades"][-50:])]
        blocks.append(table(trows, [("ts", "When", "text"), ("side", "Side", "text"), ("t", "Ticker", "text"), ("sh", "Shares", some(trows)), ("px", "Price", "num2"),
                                    ("value", "Value", "money"), ("r", "Gain on sale", "smoney")], "Trade history"))
    if p.get("log"):
        blocks.append(table([{"d": x[0], "w": x[1]} for x in reversed(p["log"][-20:])], [("d", "When", "date"), ("w", "What happened", "text")], "Splits"))
    if len(p.get("hist", [])) >= 2:
        h_ = p["hist"]
        blocks.append(chart([{"x": [x[0] for x in h_], "y": [x[1] for x in h_], "type": "scatter", "mode": "lines", "name": "Account value"}],
                            {"yaxis": {"tickprefix": "$"}}, 260, "Account value, end of each day"))
    size = paper_size(p)
    blocks.insert(1 if not size["n"] else len(blocks), size)  # on top as long as nothing was traded, at the end after that
    return {"title": "PAPER", "sub": "paper trading", "kpis": k, "notes": notes, "blocks": blocks, "next": ["LEADERS", "PORT", "SCREEN"],
            "source": "Prices from Yahoo Finance, may be delayed. Dividends are not paid in. Pretend money only. Not advice."}


def paper_cmd(ar, raw=""):
    """Place, cancel or reset. Every change happens under this user's lock."""
    op = ar[0]
    if op == "NAME":
        return paper_set_name(ar[1] if len(ar) > 1 else "", raw)
    if op == "SHOW":
        return paper_set_share(ar, raw)
    with ulock("paper"):
        p = paper_read() or paper_new()
        if op == "RESET":
            if len(ar) < 2 or ar[1] != "CONFIRM":
                return "To start over type PAPER RESET CONFIRM and the amount you want to start with. This clears your practice trades."
            to = num(re.sub(r"[$,]", "", ar[2])) if len(ar) > 2 else p["start"]
            if to is None or to != int(to) or not PAPER_LEAST <= to <= PAPER_MOST:
                raise ValueError(f"Pick an amount from ${PAPER_LEAST:,} to ${PAPER_MOST:,}, without cents.")
            n = p.get("resets", 0) + bool(p["trades"] or p["orders"])
            p = paper_new(to)
            p["resets"] = n
            wjson(paper_file(), p)
            return f"Ready. You have ${to:,.0f} of pretend money."
        if op == "CANCEL":
            oid = num(ar[1]) if len(ar) > 1 else None
            before = len(p["orders"])
            p["orders"] = [o for o in p["orders"] if not (ar[1:2] == ["ALL"] or o["id"] == oid)]
            if len(p["orders"]) == before:
                return "No open order with that number."
            wjson(paper_file(), p)
            return f"Canceled {before - len(p['orders'])} order(s)."
        # BUY / SELL
        if len(ar) < 3:
            raise ValueError("Say how much: PAPER BUY AAPL 10 for ten shares, PAPER BUY AAPL $50 for fifty dollars. A price at the end makes it a limit order.")
        t_ = ar[1]
        if not paper_ok_ticker(t_):
            raise ValueError(f"{t_}: paper trading covers US stocks and ETFs only (no crypto, futures, currencies or indexes).")
        pending = sum(o["sh"] for o in p["orders"] if o["side"] == "SELL" and o["t"] == t_)
        usd = num(ar[2][1:].replace(",", "")) if ar[2].startswith("$") else None  # an amount of money instead of a number of shares
        if op == "SELL" and ar[2] == "ALL":
            sh = round(p["pos"].get(t_, {}).get("sh", 0) - pending, 4)
        else:
            sh = None if ar[2].startswith("$") else num(ar[2].replace(",", ""))
        if ar[2].startswith("$"):
            if usd is None or usd < 1:
                raise ValueError("Enter at least $1.")
        elif not sh or sh <= 0:
            raise ValueError("Enter a number of shares above zero." if ar[2] != "ALL" else f"You do not own any {t_} that is not already in a sell order.")
        elif abs(sh - round(sh, 4)) > 1e-9:
            raise ValueError("Parts of a share can have up to four places after the point.")
        lim = num(ar[3]) if len(ar) > 3 and ar[3] != "-" else None
        if lim is not None and lim <= 0:
            raise ValueError("A limit price must be above zero.")
        now = time.time()
        recent = p.get("last_cmd") or {}
        sig = f"{op} {t_} {ar[2]} {lim}"
        if recent.get("sig") == sig and now - recent.get("at", 0) < 10:
            return "That order was already received (ignored the repeat)."
        try:
            price = paper_price(t_)
        except Exception:
            price = None
        if not price:
            raise ValueError(f"Could not get a price for {t_}. Check the ticker.")
        got = S.CACHE.get(("lastpx", t_))
        if got and now - got[0] > 300 and market_open():  # the source is down and this is its last answer: do not trade on it
            raise ValueError("The price source is not answering right now, so nothing was ordered. Try again in a few minutes.")
        if price < 1:
            raise ValueError(f"{t_} trades under $1. Paper trading is limited to stocks at $1 or more.")
        if lim is not None and not (0.2 * price <= lim <= 5 * price):
            raise ValueError(f"That limit price is far from today's {price:,.2f}. Check the number.")
        if len(p["orders"]) >= PAPER_MAX_OPEN:
            raise ValueError(f"You can have up to {PAPER_MAX_OPEN} open orders. Cancel one first.")
        have = p["pos"].get(t_, {}).get("sh", 0)
        if usd:
            sh = paper_part(usd / (lim or price))
            if op == "SELL" and have - pending > 0 and usd <= (have - pending) * (lim or price) * 1.002 + 0.01:
                sh = min(sh, round(have - pending, 4))  # everything, typed as its value from a moment ago
        if sh <= 0 or sh * (lim or price) < 0.995:
            raise ValueError("An order has to be worth at least $1.")
        if op == "SELL" and sh > have - pending + 1e-9:
            raise ValueError(f"You own {paper_n(have)} {t_}" + (f" and {paper_n(pending)} are already in sell orders." if pending else "") + (f", worth ${have * price:,.2f}." if usd and not pending else "" if pending else ".") + " No shorting here.")
        o = {"id": p.get("next_id", 1), "side": op, "t": t_, "sh": sh, "limit": lim, "ref": price, "ts": dt.datetime.now().isoformat(timespec="seconds")}
        open_ = market_open()
        first = first_minute()
        if not open_ or first:
            o["at_open"] = True
            if usd and lim is None:
                o["usd"] = usd
        p["next_id"] = o["id"] + 1
        p["last_cmd"] = {"sig": sig, "at": now}
        if op == "BUY":
            need = usd if o.get("usd") else sh * (lim or price)
            free = p["cash"] - paper_reserved(p)
            if need > free + 1e-6:
                raise ValueError(f"Not enough cash: {paper_n(sh)} {t_} at about {lim or price:,.2f} is {need:,.2f}, you have {free:,.2f} free.")
        hit = lim is None or (price <= lim if op == "BUY" else price >= lim)
        if open_ and hit and not first:
            err = paper_fill(p, o, price)
            if err:
                raise ValueError(err)
            wjson(paper_file(), p)
            return f"Done: {'bought' if op == 'BUY' else 'sold'} {paper_n(sh)} {t_} at {price:,.2f}."
        p["orders"].append(o)
        wjson(paper_file(), p)
        what = f"{op.lower()} ${usd:,.2f} of {t_}" if o.get("usd") else f"{op.lower()} {paper_n(sh)} {t_}"
        if lim is None and first:
            return f"Order {o['id']} placed: {what}. The market opened a moment ago, so it fills at the opening price in a minute."
        if lim is None:
            return f"Order {o['id']} placed: {what}. The market is closed, so it fills at the open ({next_open_text()})."
        return f"Order {o['id']} placed: {what} if the price reaches {lim:,.2f} (now {price:,.2f}). It stays open until it fills or you cancel it."


def paper_set_name(name, raw=""):
    raw_parts = str(raw or "").split()
    shown = raw_parts[1] if len(raw_parts) > 1 and raw_parts[0].upper() == "NAME" and raw_parts[1].upper() == name else name  # keep the case the user typed
    me = uid() or "local"
    if name not in ("OFF", ""):
        no_banned()
    with glock("paper_names"):
        names = paper_names()
        mine = [n_ for n_, u_ in names.items() if u_ == me]
        if name in ("OFF", ""):
            for n_ in mine:
                names.pop(n_)
            wjson(DATA / "paper_names.json", names)
            with glock("paper_share"):
                wjson(DATA / "paper_share.json", {k_: v for k_, v in paper_shares().items() if k_ != me})
            n = unshare()
            return ("Your public name is gone, and only you can see your paper account" + (" and your watchlists." if n else ".")) if mine else "You had no public name."
        if not NAME_RE.match(shown):
            raise ValueError("Public names are 3 to 20 letters, numbers or _ (no spaces).")
        if clean_text(shown.replace("_", " "), "name")[1] or clean_text(shown, "name")[1]:
            raise ValueError("Pick a different name. That one has language that is not allowed here.")
        taken = {n_.lower(): u_ for n_, u_ in names.items()}
        if taken.get(shown.lower()) not in (None, me):
            raise ValueError(f"{shown} is taken. Pick another name.")
        hidden = set((_f13_json_path(DATA / "paper_hidden.json") or []))
        if shown.lower() in hidden:
            raise ValueError("That name is not allowed. Pick another name.")
        if not mine:  # what was shared under a name given up earlier does not come back with the new one
            unshare()
        for n_ in mine:
            names.pop(n_)
        names[shown] = me
        wjson(DATA / "paper_names.json", names)
    return f"Your public name is {shown}. It shows on ideas and lists you post, nothing else."


def _f13_json_path(f):
    try:
        return json.loads(pathlib.Path(f).read_text(encoding="utf-8"))
    except Exception:
        return None


def _paper_board_read():
    """The leaderboard as it may be shown right now. Who went private a second ago is gone here at once, whatever the saved copy still holds."""
    b = _f13_json_path(DATA / "paper_board.json")
    if not isinstance(b, dict):
        return None
    sh, names, bn, rows = paper_shares(), paper_names(), banned(), []
    for r in b.get("rows", []):
        u_ = names.get(r.get("name"))
        lv = sh.get(u_, 0) if u_ and r.get("u") == u_ and u_ not in bn else 0
        if lv in (1, 2):
            rows.append({k_: v for k_, v in r.items() if k_ != "u" and (lv == 2 or k_ not in ("n", "top", "pos"))})
    return {**b, "rows": rows}


def paper_board_rebuild():
    """Value the accounts of everyone who asked to be on the board and rank them by return. Run in the background every few minutes."""
    names, sh = paper_names(), paper_shares()
    accts, waiting = [], 0
    bn = banned()
    for n_, u_ in names.items():
        if u_ in bn or sh.get(u_) not in (1, 2):
            continue
        p = _f13_json_path(DATA / "paper.json") if u_ == "local" else paper_read(u_)
        if not p or len(p.get("trades", [])) < PAPER_MIN_TRADES:
            continue
        if not paper_ready(p):
            waiting += 1
            continue
        accts.append((n_, u_, p))
    tick = sorted({t_ for _, _, p in accts for t_ in p["pos"]})
    px = {}
    if tick:
        try:
            c = closes(tick, "5d")
            px = {t_: float(c[t_].dropna().iloc[-1]) for t_ in tick if t_ in c.columns and c[t_].dropna().size}
        except Exception as e:
            loop_log("paper board prices", e)
    rows = []
    for n_, u_, p in accts:
        val = paper_value(p, px)
        r = {"name": n_, "u": u_, "ret": (val / p["start"] - 1) * 100, "val": val, "trades": len(p["trades"]), "since": p["created"][:10], "resets": p.get("resets", 0)}
        if sh.get(u_) == 2:
            pos = [{"t": t_, "w": v["sh"] * (px.get(t_) or v["cost"]) / val * 100 if val else None,
                    "g": (px[t_] / v["cost"] - 1) * 100 if px.get(t_) and v["cost"] else None} for t_, v in p["pos"].items()]
            pos.sort(key=lambda x: -(x["w"] or 0))
            r.update(n=len(pos), top=pos[0]["t"] if pos else "cash", pos=pos[:60])
        rows.append(r)
    rows.sort(key=lambda r: -r["ret"])
    wjson(DATA / "paper_board.json", {"at": dt.datetime.now().isoformat(timespec="seconds"), "rows": rows, "waiting": waiting})
    return len(rows)


@fn("seen", "What other members can see of you", "SEEN", ticker=False, hidden=True)
def seen(t="", a="", **kw):
    """For Settings and the question who may see the paper account. Read from the files other members' pages are made from, so it cannot say one thing and show another."""
    if hosted() and not uid():
        return {"signed": False}
    me, nm = uid() or "local", my_name()
    streak = me in (_gread("updown.json", {}).get("show") or {})
    return {"signed": True, "name": nm, "share": paper_share(), "words": share_words() + (" Your Up or down streak is on its list." if streak and nm else ""), "ideas": sum(1 for x in _ideas() if x.get("u") == me),
            "lists": [v["list"] for v in _lists().values() if v.get("owner") == me] if nm else []}


@fn("leaders", "Paper trading leaderboard: who is up the most with pretend money", "LEADERS", ticker=False, group="Portfolio")
def leaders(t="", a="", **kw):
    ar = args(a)
    if ar[:1] == ["HIDE"] and len(ar) > 1:
        admins = {x.strip() for x in os.environ.get("RT_ADMIN", "").split(",") if x.strip()}
        if hosted() and uid() not in admins:
            raise ValueError("Only the site owner can hide a name.")
        with glock("paper_names"):
            names = paper_names()
            gone = [n_ for n_ in names if n_.lower() == ar[1].lower()]
            for n_ in gone:
                names.pop(n_)
            wjson(DATA / "paper_names.json", names)
            hid = set(_f13_json_path(DATA / "paper_hidden.json") or [])
            hid.add(ar[1].lower())
            wjson(DATA / "paper_hidden.json", sorted(hid))
        paper_board_rebuild()
        ar = []
    b = _paper_board_read()
    if not b or time.time() - dt.datetime.fromisoformat(b["at"]).timestamp() > 900:
        try:
            paper_board_rebuild()
            b = _paper_board_read()
        except Exception as e:
            loop_log("paper board", e)
    rows = (b or {}).get("rows", [])
    if ar:
        return _leader_stocks(rows, ar[0])
    me = next((n_ for n_, u_ in paper_names().items() if u_ == (uid() or "local")), None)
    out = []
    for i, r in enumerate(rows[:100]):
        x = {k_: v for k_, v in r.items() if k_ != "pos"}
        x.update(rank=i + 1, _cls="total" if r["name"] == me else "", hold=f"{r['n']}, biggest {r['top']}" if r.get("n") else "Cash" if r.get("n") == 0 else "Private")
        if r.get("pos") is not None:
            x["_cmd"] = f"LEADERS {r['name'].upper()}"
        out.append(x)
    notes = ["Pretend money, ranked by return, whatever amount somebody practices with. Paper accounts are private: whoever is here switched it on. Click somebody who shows their stocks to see all of them.",
             f"After you switch it on under Paper account, you show up {PAPER_WAIT}. A reset starts the clock again and is shown. Updated every few minutes."]
    if b and b.get("waiting"):
        notes.append(f"{b['waiting']} more traders will appear once they meet those rules.")
    if b:
        notes.append(f"Last update {b['at'][11:16]} server time, {len(rows)} traders.")
    k = [kpi("Traders", len(rows), "num0")]
    if rows:
        k += [kpi("Best return", rows[0]["ret"], "spct1"), kpi("Median return", float(np.median([r["ret"] for r in rows])), "spct1"),
              kpi("Beating zero", sum(1 for r in rows if r["ret"] > 0) / len(rows) * 100, "pct1")]
    blocks = [table(out, [("rank", "#", "num0"), ("name", "Trader", "text"), ("ret", "Return", "spct1"), ("val", "Account value", "money"),
                          ("trades", "Trades", "num0"), ("hold", "Stocks", "text"), ("since", "Started", "text"), ("resets", "Resets", "num0")], "Top 100")
              if out else {"type": "text", "text": "Nobody shows an account yet. Make a few practice trades, then switch it on under Paper account."}]
    if uid() or not hosted():
        blocks.append({"type": "share", "level": paper_share(), "title": "You", "text": share_words()})
    return {"title": "LEADERS", "sub": "paper trading leaderboard", "kpis": k, "notes": notes, "blocks": blocks, "next": ["PAPER"],
            "source": "Pretend money only. Values use the latest prices from Yahoo Finance. Not advice."}


def _leader_stocks(rows, who):
    """The stocks of one person who chose to show them. The same answer for a private account and for a name that does not exist."""
    i = next((k_ for k_, r in enumerate(rows) if r["name"].upper() == who and r.get("pos") is not None), None)
    if i is None:
        raise ValueError("Nobody with that name shows their stocks.")
    r = rows[i]
    cash = max(0.0, 100 - sum(x["w"] or 0 for x in r["pos"]))
    out = [{**x, "_cmd": f"{x['t']} DES"} for x in r["pos"]] + ([{"t": "Cash", "w": cash, "g": None}] if cash >= 0.05 else [])
    return {"title": "LEADERS", "sub": r["name"], "kpis": [kpi("Rank", f"{i + 1} of {len(rows)}", "text"), kpi("Return", r["ret"], "spct1"), kpi("Trades", r["trades"], "num0"),
                                                           kpi("Started", r["since"], "text")],
            "notes": [f"{r['name']} chose to show this paper account. Pretend money, not advice."],
            "blocks": [table(out, [("t", "Stock", "text"), ("w", "Share of the account %", "num1"), ("g", "Gain %", "spct1")], f"What {r['name']} holds")],
            "next": ["LEADERS"], "source": "Pretend money only. Values use the latest prices from Yahoo Finance. Not advice."}


def idea_prices(splits, now):
    """Keep the price of every idea comparable: the opening price for one posted while the market was closed, and in today's shares after a split.
    x["at"] is the day the price is from, x["sp"] the splits already worked in."""
    day, got = now.date().isoformat(), {}
    for t_ in {x["t"] for x in _ideas() if x.get("wait")}:
        got[t_] = paper_open_price(t_, day)
        if not got[t_] and now.hour >= 10:  # no opening price came: the price now
            try:
                got[t_] = paper_price(t_)
            except Exception:
                pass
    with glock("ideas"):
        L, change = _ideas(), False
        for x in L:
            if x.get("wait"):
                if got.get(x["t"]):
                    x.update(px=got[x["t"]], at=day)
                    x.pop("wait")
                    change = True
                continue
            for d, r in sorted(splits.get(x["t"]) or []):
                if x.get("px") and d not in x.get("sp", []) and (x.get("at") or et_day(x["ts"])) < d <= day:
                    x["px"] /= r
                    x.setdefault("sp", []).append(d)
                    change = True
        if change:
            wjson(DATA / "ideas.json", L)


def paper_jobs():
    """Background: fill orders for everyone, save each account's value after the close, refresh the leaderboard."""
    ud = DATA / "users"
    users = [p_.name for p_ in ud.iterdir() if (p_ / "paper.json").exists()] if ud.exists() else []
    if (DATA / "paper.json").exists():
        users.append(None)
    is_open = market_open()
    now = et_now()
    day = now.date().isoformat()
    slot = day + ("b" if now.hour >= 15 else "")  # splits are looked up twice a day: right after the open, and before the close for one that Yahoo lists late
    splits = {}
    if is_open and (now.hour, now.minute) >= (9, 31):
        accts = [p for p in (_f13_json_path(paper_file(u)) or {} for u in users) if p.get("trades") or p.get("orders")]
        try:
            if _PSPLIT["slot"] != slot or any(p.get("split_ck", "") < slot for p in accts):
                splits = paper_split_list({x["t"] for p in accts for x in p.get("trades", []) + p.get("orders", [])} | {x["t"] for x in _ideas()}, slot)
            idea_prices(splits, now)
        except Exception as e:
            loop_log("paper splits", e)
    snap = now.weekday() < 5 and day not in PAPER_HOLIDAYS and (now.hour, now.minute) >= (16, 15)
    for u in users:
        tok = S.USER.set(u)
        try:
            p = paper_read()
            if not p:
                continue
            want_split = bool(splits) and (p["trades"] or p["orders"]) and p.get("split_ck", "") < slot
            want_fill = is_open and p["orders"]
            want_snap = snap and (not p.get("hist") or p["hist"][-1][0] != day)
            if not (want_fill or want_snap or want_split):
                continue
            tick = set(p["pos"]) | {o["t"] for o in p["orders"]}
            px = paper_prices(tick)
            with ulock("paper"):
                p = paper_read()
                if want_split:
                    paper_splits(p, day, splits)
                    if all(splits.get(t_) is not None for t_ in tick):
                        p["split_ck"] = slot
                if want_fill:
                    paper_try_orders(p, px)
                if want_snap:
                    p.setdefault("hist", []).append([day, round(paper_value(p, px), 2)])
                    p["hist"] = p["hist"][-400:]
                wjson(paper_file(), p)
        except Exception as e:
            loop_log(f"paper user={u or 'local'}", e)
        finally:
            S.USER.reset(tok)
    if time.time() - S.CACHE.get(("paper_board_tick",), (0, 0))[0] > 300:
        S.CACHE[("paper_board_tick",)] = (time.time(), 0)
        try:
            paper_board_rebuild()
        except Exception as e:
            loop_log("paper board", e)


# ------------------------------------------------------------------ 0.17 community: LEARN (learning paths), LISTS (shared watchlists), IDEAS (idea posts)
def my_name():
    me = uid() or "local"
    return next((n_ for n_, u_ in paper_names().items() if u_ == me), None)


def a_day(what, most, look=False):
    """May this person do that once more today? Counts it, unless look. For things that cost the whole site something."""
    today = dt.date.today().isoformat()
    with ulock("a_day"):
        f = udir() / "a_day.json"
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            d = d if d.get("day") == today else {}
        except Exception:
            d = {}
        if d.get(what, 0) >= most:
            return False
        if not look:
            wjson(f, {**d, "day": today, what: d.get(what, 0) + 1})
    return True


def is_owner():
    admins = {x.strip() for x in os.environ.get("RT_ADMIN", "").split(",") if x.strip()}
    return (not hosted()) or (uid() in admins)


def name_form(cmd, why):
    return form(cmd + " NAME {name}", [("name", "Public name (3 to 20 letters, numbers or _)", "")], "Save name", why)


def _gread(name, default):
    return shared_read(name, default)


# ---------- LEARN
LEARN_PATHS = [
    ("A", "Investing basics", "What you are actually buying, and how to not get wiped out."),
    ("B", "Reading a company", "The handful of numbers that tell you if a business is any good."),
    ("C", "Markets and the economy", "Rates, the Fed, inflation and earnings season, and why they move stocks."),
    ("D", "Practice trading", "Orders, position size and judging your own calls, using pretend money."),
]
LESSONS = [
    ("A1", "What a stock is",
     "A share is a small piece of ownership in a company. If a company has 1 billion shares and you own 1,000, you own one millionth of it, including a slice of its future profits.\n\n"
     "The price moves because buyers and sellers keep agreeing on new prices, mostly based on what they expect the company to earn later, not what it earns today.\n\n"
     "Market cap is the price of one share times the number of shares. It tells you what the whole company is worth to the market, which is why a $50 stock can be a bigger company than a $500 stock.",
     "AAPL DES", "Open Apple's overview and find its market cap.",
     "What is market cap?", ["Share price times the number of shares", "The company's yearly sales", "The highest price the stock ever hit"], 0),
    ("A2", "Index funds and the S&P 500",
     "The S&P 500 is a list of about 500 of the largest US companies, weighted by size, so the biggest companies move it the most. When people say \"the market\", they usually mean this.\n\n"
     "An index fund like SPY or IVV simply owns everything in the index. Over long periods most professional fund managers have done worse than the S&P 500 after fees (S&P's SPIVA reports track this).\n\n"
     "That is why a good habit is to compare every idea, and your whole portfolio, with just owning the index.",
     "SPY ETF", "Look inside SPY and see how much its top 10 companies make up.",
     "Why compare your portfolio with the S&P 500?", ["It shows whether your picks beat simply owning the market", "Because the S&P 500 never goes down", "Because index funds pay higher dividends"], 0),
    ("A3", "Not putting all your eggs in one basket",
     "If one stock is half your portfolio, one bad earnings report can sink everything. Spreading money across different companies and industries lowers that risk.\n\n"
     "But owning 10 stocks that all move together (say, 10 chip makers) is not much safer than owning one. What matters is how differently they move.\n\n"
     "The Report card tab on PORT checks how much of your money sits in your top 3 holdings and how closely they move together.",
     "PORT", "Open your portfolio and look at the Report card tab.",
     "Which portfolio is most spread out?", ["10 stocks from 10 different industries", "10 different chip stocks", "One stock you know really well"], 0),
    ("A4", "Losses are harder to undo than gains",
     "A drop and a rise of the same size do not cancel out. If a stock falls 50%, it has to rise 100% to get back to where it started. A 20% drop needs a 25% gain.\n\n"
     "That is why big losses matter so much, and why many investors care about the worst drop (drawdown) as much as the return.\n\n"
     "Look at any chart and find the biggest fall from a high. Ask yourself whether you would have held through it.",
     "QQQ GP", "Open the Nasdaq 100 chart and find its biggest drop in the last year.",
     "A stock falls 50%. How much does it need to rise to get back to even?", ["100%", "50%", "75%"], 0),
    ("B1", "Sales, profit and margins",
     "Revenue (sales) is all the money coming in. Net income (profit) is what is left after every cost, interest and tax.\n\n"
     "Margin is profit divided by revenue. A 25% net margin means the company keeps 25 cents of every dollar it sells. Higher margins usually mean a stronger business that is harder to copy.\n\n"
     "Watch the trend: margins that rise over several years are a good sign; margins that shrink often mean competition is biting.",
     "NVDA FA", "Open Nvidia's financials and compare revenue with net income.",
     "Net margin is...", ["Net income divided by revenue", "Revenue minus debt", "The share price divided by sales"], 0),
    ("B2", "The P/E ratio",
     "P/E is the share price divided by a year of profit per share. A P/E of 20 means you pay $20 for every $1 the company earns in a year.\n\n"
     "Trailing P/E uses the last 12 months of actual profit. Forward P/E uses analysts' guesses for next year. A forward P/E far below the trailing one means profits are expected to grow fast.\n\n"
     "A low P/E is not automatically cheap: the profits might be about to fall. A high P/E is not automatically expensive if profits grow quickly.",
     "NVDA SCORE", "Open Nvidia's scorecard and find its P/E and forward P/E.",
     "A stock trades at $100 and earned $5 a share last year. What is its P/E?", ["20", "5", "500"], 0),
    ("B3", "Free cash flow",
     "Profit on paper is not the same as cash in the bank. Free cash flow is the cash a business makes from operations minus what it spends on equipment and buildings.\n\n"
     "It is the money a company can use to pay dividends, buy back shares, pay off debt or grow, so many investors trust it more than reported profit.\n\n"
     "If profit keeps rising but free cash flow does not, find out why.",
     "AAPL SCORE", "Open Apple's scorecard and read the free cash flow check.",
     "Free cash flow is...", ["Cash from operations minus spending on equipment", "Total sales for the year", "Cash the company borrowed"], 0),
    ("B4", "What a DCF can and cannot tell you",
     "A discounted cash flow (DCF) adds up all the cash a company should make in the future, then shrinks future dollars back to today's value, because a dollar later is worth less than a dollar now.\n\n"
     "The answer depends heavily on your guesses for growth and the discount rate. Small changes can swing the value a lot, so treat it as a way to test assumptions, not a precise price.\n\n"
     "The most useful trick: ask what growth today's price already assumes. The DCF page tells you.",
     "NVDA DCF", "Open Nvidia's DCF and read what growth the price implies.",
     "Why do two people get very different DCF values for the same stock?", ["They used different growth and discount rate guesses", "One of them used the wrong ticker", "DCF only works for banks"], 0),
    ("C1", "Interest rates and the yield curve",
     "Treasury yields are what the US government pays to borrow for different lengths of time. Normally longer loans pay more.\n\n"
     "When short-term yields are higher than long-term ones, the curve is called inverted. That has happened before most US recessions, though the timing has varied a lot and it has given false alarms.\n\n"
     "Higher rates also make future profits worth less today, which tends to hit fast-growing stocks hardest.",
     "YCRV", "Open the yield curve and compare the 2-year with the 10-year yield.",
     "An inverted yield curve means...", ["Short-term yields are above long-term yields", "All yields are zero", "Stocks must fall the next day"], 0),
    ("C2", "The Fed",
     "The Federal Reserve sets a target for short-term interest rates (the fed funds rate). It raises rates to cool inflation and cuts them to support jobs and growth.\n\n"
     "Markets react to what the Fed does compared with what people expected. A rate cut that everyone saw coming may barely move stocks.\n\n"
     "The FED page shows the path of rate changes the market is currently pricing in.",
     "FED", "Open the Fed page and see how many cuts or hikes the market expects.",
     "Why might stocks not move when the Fed cuts rates?", ["The cut was already expected", "Rate cuts never affect stocks", "The Fed does not set any rates"], 0),
    ("C3", "Inflation",
     "Inflation is how fast prices rise. The CPI report measures it monthly for consumers. The Fed aims for about 2% a year, measured by a similar index called PCE.\n\n"
     "High inflation usually means higher interest rates for longer, which can weigh on stocks and bonds.\n\n"
     "Inflation reports are some of the biggest scheduled market movers. The calendar marks them in red.",
     "ECO", "Open the economy page and find the latest inflation number.",
     "What yearly inflation rate does the Fed aim for?", ["About 2%", "About 0%", "About 10%"], 0),
    ("C4", "Earnings season",
     "US companies report results every quarter. What moves the stock is how the results and the outlook compare with what analysts expected, not whether the numbers were good in general.\n\n"
     "That is why a company can beat on profit and still fall: maybe its forecast for next quarter disappointed.\n\n"
     "The calendar shows upcoming earnings for the biggest companies plus anything on your watchlist or in your portfolio.",
     "CAL", "Open the calendar and find the next big earnings report.",
     "A company reports record profit but the stock falls. What is the most likely reason?", ["Results or the forecast were below what people expected", "Record profits are always bad news", "The market was closed"], 0),
    ("D1", "Market orders and limit orders",
     "A market order buys or sells right away at the current price. It always fills during market hours, but you do not control the exact price.\n\n"
     "A limit order only fills at your price or better. It protects you from paying too much, but it may never fill if the price does not reach your number.\n\n"
     "Try both on the paper trading page with pretend money.",
     "PAPER", "Open paper trading and place a small limit order.",
     "You place a limit buy at $90 while the stock is at $95. What happens?", ["It waits and only fills if the price drops to $90 or lower", "It buys right away at $95", "It buys right away at $90"], 0),
    ("D2", "How big should a position be?",
     "Decide first how much you are willing to lose on one idea, often 1% or less of your account, and where you would admit you were wrong (your stop).\n\n"
     "Then size the position: shares = money you are willing to lose / distance from your entry to your stop.\n\n"
     "With $100,000, risking 1% ($1,000) with a stop $5 below your entry, that is 200 shares.",
     "RISK", "Open the position size calculator and try your own numbers.",
     "Account $100,000, you risk 1%, your stop is $5 below your entry. How many shares?", ["200", "1,000", "20"], 0),
    ("D3", "Following famous investors",
     "Big funds report their US stock holdings every quarter on a form called 13F, up to 45 days after the quarter ends.\n\n"
     "That means you see what they owned weeks or months ago. They may have sold since, and you never see their short positions or exact timing.\n\n"
     "Use it for ideas, not as a signal to copy.",
     "FUNDS", "Open the big funds page and look at what was most bought last quarter.",
     "What is the main catch with copying a fund's 13F?", ["The data is up to 45 days old when filed", "13F filings are secret", "Funds must hold every stock forever"], 0),
    ("D4", "Judging your own calls",
     "It is easy to remember the calls that worked and forget the rest. Writing ideas down, with a date and a price, fixes that.\n\n"
     "The ideas page records the price when someone posts, then shows how it has moved since. Over time you can see whose calls actually hold up, including your own.\n\n"
     "Post your reasons, not just a ticker, so you can check later whether you were right for the right reason.",
     "IDEAS", "Open the ideas page and read a few posts.",
     "Why write down your ideas with the date and price?", ["So you can check honestly how they turned out", "So nobody else can buy the stock", "Because it makes the stock go up"], 0),
]
LESSON = {x[0]: x for x in LESSONS}


# ---------- LEARN extras: "Go deeper" sections and find-it missions (find a real number somewhere in the terminal, or do a thing)
LEARN_PATHS.append(("E", "Reading a chart", "Candles, moving averages, momentum and volatility, using the chart and its Indicators button."))
LESSONS += [
    ("E1", "Candles and timeframes",
     "Each candle is one period: a day on most charts, five minutes on 1D. The fat body runs from the open to the close. Green means it closed higher than it opened, red lower. The thin wicks show the highest and lowest prices traded in that period.\n\n"
     "The timeframe buttons (1D, 5D, 1M, 1Y...) change how much history you see and how long each candle is. A stock can look like it is crashing on 5D and still be in a calm uptrend on 1Y, so always check at least two timeframes before you decide anything.\n\n"
     "Volume, the bars under the price, shows how many shares changed hands. Big moves on big volume carry more weight than big moves on thin volume.",
     "SPY GP 1Y", "Open SPY's 1-year chart and hover over a few candles to read their open, high, low and close.",
     "A long upper wick on a candle means...", ["Price went much higher during the day but sold off before the close", "The stock paid a dividend", "Volume was unusually low"], 0),
    ("E2", "Moving averages",
     "A moving average smooths the price into one line: the 50-day average is the mean of the last 50 closes, redrawn every day. Price above a rising average is the textbook picture of an uptrend; below a falling one, a downtrend.\n\n"
     "A simple average (SMA) weighs every day the same. An exponential average (EMA) leans on recent days, so it turns faster. Short ones like the 9 or 20 EMA follow swings; long ones like the 200-day show the big trend.\n\n"
     "Averages lag by design. They describe what already happened, so treat crosses as context, not as signals that predict the next move.",
     "SPY GP 1Y", "Open a chart, tap Indicators and add an exponential moving average with length 20.",
     "Compared with a simple moving average of the same length, an exponential one...", ["Reacts faster to recent prices", "Ignores the last few days", "Only works on weekly charts"], 0),
    ("E3", "RSI and momentum",
     "RSI (relative strength index) squeezes recent gains and losses into a 0 to 100 scale. Above 70 is called overbought, below 30 oversold, but strong stocks can stay above 70 for weeks.\n\n"
     "The more useful read is divergence: price makes a new high while RSI makes a lower high. That says the push behind the move is fading, even if price has not turned yet.\n\n"
     "MACD and Stochastic measure the same idea in different ways. Pick one you understand rather than stacking all three.",
     "QQQ GP 6M", "Open the Nasdaq 100 chart and find the RSI line in the strip under the price.",
     "RSI above 70 means...", ["Price has risen fast lately; it does not guarantee a drop", "The stock will fall tomorrow", "The company is profitable"], 0),
    ("E4", "Volatility and ATR",
     "Volatility is how much a price usually moves. ATR (average true range) gives it in dollars: an ATR of $5 means the stock has typically moved about $5 a day lately.\n\n"
     "Traders use it to set stops that are not inside normal noise. A stop $1 away on a stock with a $5 ATR will get hit by an ordinary day.\n\n"
     "Bollinger bands do the same job visually: they widen when the stock gets jumpy and squeeze together when it goes quiet, which often comes before a big move.",
     "AAPL GP 6M", "Open Apple's chart, tap Indicators and add ATR.",
     "A stock has an ATR of $4. A stop $1 below today's price is...", ["Likely to be hit by normal daily noise", "Very safe", "Required by law"], 0),
]
LESSON = {x[0]: x for x in LESSONS}


def _close(t, n=None):
    s = daily(t, 5)[0]["close"].dropna()
    return s if n is None else s.tail(n)


def _m_ret(t, days):
    return ret(_close(t), days)


def _m_atr(t, n=14):
    df = daily(t, 5)[0]
    pc = df["close"].shift(1)
    tr_ = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return float(tr_.ewm(alpha=1 / n, adjust=False).mean().iloc[-1])


def _pref(k):
    try:
        return str(json.loads((udir() / "prefs.json").read_text(encoding="utf-8")).get(k, "") or "")
    except Exception:
        return ""


def _did_limit():
    p = paper_read()
    return any(o.get("limit") for o in p.get("orders", [])) or any(x.get("limit") for x in p.get("trades", []))


def _did_idea():
    me = uid() or "local"
    return any(x.get("u") == me for x in _ideas())


def _wl_sectors():
    d = wls_load()
    names = d["lists"].get(d["active"], [])[:12]
    secs = {(info(x).get("sector") or "") for x in names}
    secs.discard("")
    return len(secs)


# kind "num": (prompt, page to open, live getter, unit, abs tolerance, relative tolerance, how to show it)
# kind "do":  (prompt, page to open, checker, what done looks like)
LESSON_X = {
    "A1": {"deep": "Worked example: a company with 2 billion shares at $150 is worth $300 billion. If it buys back 100 million shares, each remaining share owns a slightly bigger slice, even if the business does not change. That is why share counts matter, not just prices.",
           "find": ("num", "What is Nvidia's market cap, in billions of dollars?", "NVDA DES", lambda: metrics("NVDA")["mcap"] / 1e9, "B", 0, 0.03, "${:,.0f}B")},
    "A2": {"deep": "Worked example: if the S&P 500 returned 10% a year and your picks returned 8% after a lot of work and stress, the index won. Over 20 years, $10,000 at 10% grows to about $67,000; at 8% to about $47,000. Small yearly gaps compound into big ones.",
           "find": ("num", "How much is SPY up or down so far this year, in percent?", "SPY GP YTD", lambda: ytd(_close("SPY")), "%", 0.6, 0, "{:+.1f}%")},
    "A3": {"deep": "Worked example: a portfolio of NVDA, AMD, AVGO and TSM looks like four stocks, but it is one bet on chips. When chips fell 30%, all four fell together. Add a bank, a drug maker and a utility and a bad month for chips hurts far less.",
           "find": ("do", "Put stocks from at least 3 different sectors in your watchlist (for example a tech company, a bank and a drug maker).", "WL", lambda: _wl_sectors() >= 3, "Your watchlist covers at least 3 sectors.")},
    "A4": {"deep": "Worked example: lose 30% and you need +43% to get back. Lose 60% and you need +150%. This is why risk control matters more than finding the perfect stock: one huge loss can undo years of good picks.",
           "find": ("num", "How far is QQQ below its highest close of the last year, in percent? (0 if it is at the high)", "QQQ GP 1Y", lambda: abs((float(_close("QQQ").iloc[-1]) / float(_close("QQQ", 253).max()) - 1) * 100), "%a", 0.8, 0, "{:.1f}% below")},
    "B1": {"deep": "Worked example: two shops each sell $1 million a year. One keeps $200,000 (20% margin), the other $30,000 (3%). If costs rise 5%, the first still earns well, the second may lose money. Thin margins leave no room for mistakes.",
           "find": ("num", "What is Nvidia's net margin, in percent?", "NVDA DES", lambda: metrics("NVDA")["nm"], "%", 1.0, 0, "{:.1f}%")},
    "B2": {"deep": "Worked example: two stocks both trade at a P/E of 30. One grows profit 40% a year, so in two years its P/E on today's price drops to about 15. The other grows 2%, so it stays near 29. Same P/E today, very different bargains. That is the idea behind the PEG ratio.",
           "find": ("num", "What is Tesla's trailing P/E?", "TSLA DES", lambda: metrics("TSLA")["pe"], "x", 0, 0.04, "{:.1f}")},
    "B3": {"deep": "Worked example: a company reports $1 billion of profit but spent $1.4 billion on new factories. Its free cash flow is negative even though it is 'profitable'. That can be fine if the factories pay off, but it means the business is not funding itself yet.",
           "find": ("num", "What is Microsoft's free cash flow over the last 12 months, in billions of dollars?", "MSFT DES", lambda: metrics("MSFT")["fcf"] / 1e9, "B", 0, 0.04, "${:,.1f}B")},
    "B4": {"deep": "Worked example: change the growth rate in a DCF from 10% to 12% and the fair value can jump 20% or more. That sensitivity is the lesson. Use the grid on the DCF page to see a range, and be suspicious of any single precise number.",
           "find": ("num", "Run Microsoft's DCF with the default settings. What fair value per share does it show?", "MSFT DCF", lambda: next(k["v"] for k in dcf(t="MSFT")["kpis"] if k["k"] == "Fair value / share"), "$", 0, 0.03, "${:,.2f}")},
    "C1": {"deep": "Worked example: when the 10-year yield rises from 3% to 5%, a safe bond pays a lot more, so investors demand more from stocks too. Fast-growing companies whose profits are far in the future usually get hit hardest, because those future dollars are now worth less today.",
           "find": ("num", "What is the 10-year Treasury yield right now, in percent?", "YCRV", lambda: paper_price("^TNX"), "%", 0.15, 0, "{:.2f}%")},
    "C2": {"deep": "Worked example: when the 3-month yield sits above the 10-year (an inverted curve), markets expect the Fed to cut later, often because they expect the economy to slow. Inversions have come before most US recessions, though the timing has varied a lot.",
           "find": ("num", "How much higher is the 10-year yield than the 3-month yield, in percentage points? (negative if the curve is inverted)", "YCRV", lambda: paper_price("^TNX") - paper_price("^IRX"), "pp", 0.2, 0, "{:+.2f} points")},
    "C3": {"deep": "Worked example: at 3% inflation, $100 buys about $74 of today's goods after 10 years. Stocks of companies that can raise prices without losing customers tend to hold up best; cash under a mattress loses ground every year.",
           "find": ("num", "TIP is a fund of inflation-protected Treasury bonds. What is its return over the last year, in percent?", "TIP GP 1Y", lambda: _m_ret("TIP", 252), "%", 1.0, 0, "{:+.1f}%")},
    "C4": {"deep": "Worked example: a company beats profit estimates by 5% but the stock falls 8%. That happens when guidance (what they expect next quarter) disappoints, or when the beat was already priced in. The forecast usually matters more than the last quarter.",
           "find": ("do", "Turn on Earnings dates on any chart: open a chart, tap Indicators and add Earnings dates.", "AAPL GP 2Y", lambda: "EARN" in _pref("chart_ind").upper(), "Earnings dates are on your charts.")},
    "D1": {"deep": "Worked example: a stock is $100. A market buy fills right away near $100, maybe a few cents worse in a fast market. A limit buy at $95 only fills if it trades at $95 or lower, and it might never fill. You trade certainty of price for certainty of a fill.",
           "find": ("do", "Place a practice limit order on the PAPER page: buy 1 share of any stock with a limit a little under today's price.", "PAPER", _did_limit, "You have placed a limit order.")},
    "D2": {"deep": "Worked example: with $10,000 and a 1% risk rule, you can lose $100 on a trade. If your stop is 8% below the entry, the position can be $100 / 0.08 = $1,250. A tighter stop allows a bigger position; a wider stop, a smaller one.",
           "find": ("num", "You have $10,000, risk 1% per trade and set a stop 8% below your buy price. How many dollars can the position be? (The RISK page does this math.)", "RISK", lambda: 1250.0, "$", 1, 0, "${:,.0f}")},
    "D3": {"deep": "Worked example: a famous fund reports owning a stock in its 13F, but the filing is up to 45 days old and shows nothing about hedges or sales since. By the time you see it, they may have sold. Use it as an idea list, not a buy signal.", "find": None},
    "D4": {"deep": "Worked example: write down why you bought, what would prove you wrong and when you will check. Three months later, compare. People who keep this kind of journal find out quickly whether their reasons work or whether they just got lucky.",
           "find": ("do", "Post an idea on the IDEAS page: pick a stock, say bullish or bearish and write why in a sentence or two.", "IDEAS", _did_idea, "You have posted an idea.")},
    "E1": {"deep": "Worked example: on a daily chart, a candle that opens at $100, trades up to $108, and closes at $101 has a long upper wick. Buyers pushed hard and sellers took it all back by the close, which often says demand at that price is thin.",
           "find": ("num", "On SPY's 1-year chart, what was the highest price it traded at (the 1Y high)?", "SPY GP 1Y", lambda: float(daily("SPY", 5)[0]["high"].tail(253).max()), "$", 0, 0.004, "${:,.2f}")},
    "E2": {"deep": "Worked example: many traders watch whether price holds above the 50-day average during pullbacks. When it does several times in a row, the average starts to act like a floor. When it breaks and the average turns down, the trend is in question.",
           "find": ("do", "Add a 20-length exponential moving average to your charts with the Indicators button.", "SPY GP 6M", lambda: "EMA:20" in _pref("chart_ind").upper().replace(" ", ""), "Your charts show the 20 EMA.")},
    "E3": {"deep": "Worked example: a stock runs from $100 to $130 and RSI peaks at 80. It pulls back, then climbs to $135, but RSI only reaches 65. The new high came with less force behind it, a bearish divergence worth noticing.",
           "find": ("num", "What is QQQ's RSI 14 right now?", "QQQ GP 6M", lambda: float(rsi(_close("QQQ")).iloc[-1]), "", 1.5, 0, "{:.1f}")},
    "E4": {"deep": "Worked example: a $50 stock with a $2 ATR moves about 4% on a normal day. A trader might set a stop 2 ATRs away, $4 below the entry, so ordinary noise does not knock them out.",
           "find": ("num", "What is Apple's ATR 14, in dollars? (Add ATR on the chart to see it.)", "AAPL GP 6M", lambda: _m_atr("AAPL"), "$", 0, 0.06, "${:.2f}")},
}


def learn_parse_num(raw, unit):
    """'4.5T', '$4,512B', '182.4x', '-3.2%' -> a number in the unit the question asks for."""
    s_ = str(raw or "").strip().upper().replace(",", "").replace("$", "").replace("%", "").replace("X", "").replace(" ", "")
    m = re.fullmatch(r"([+-]?\d*\.?\d+)([KMBT]?)", s_)
    if not m:
        return None
    v, suf = float(m.group(1)), m.group(2)
    if unit == "B":
        v = v * {"T": 1000, "B": 1, "M": 0.001, "K": 1e-6}.get(suf, 1)
        if not suf and v > 1e6:
            v = v / 1e9
    elif suf:
        v = v * {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}[suf]
    return v


def learn_check(lid, raw):
    x = (LESSON_X.get(lid) or {}).get("find")
    if not x:
        return False, "This lesson has no find-it task."
    if x[0] == "do":
        try:
            ok_ = bool(x[3]())
        except Exception:
            ok_ = False
        return (True, "Done: " + x[4]) if ok_ else (False, "Not yet. Do it on the page, then come back and tap Check again.")
    _, q, cmd, getter, unit, atol, rtol, show = x
    v = learn_parse_num(raw, unit)
    if v is None:
        return False, "Type just the number, for example 182.4 or 4.5T."
    try:
        real = float(getter())
    except Exception:
        return True, "The live number could not be loaded right now, so this one counts as done."
    if unit == "%a":
        v = abs(v)
    tol = max(atol, abs(real) * rtol)
    if abs(v - real) <= tol:
        return True, f"Spot on. The live figure is {show.format(real)}."
    hint = "a bit high" if v > real else "a bit low"
    return False, f"Not quite: {raw} is {hint}. Look again on {cmd} (numbers move during the day, so close is fine)."


def learn_next(lid, done):
    """The next lesson to take: the rest of this path first, then the first unfinished lesson anywhere."""
    ids = [x[0] for x in LESSONS]
    i = ids.index(lid)
    for nx in ids[i + 1:] + ids[:i]:
        if nx not in done:
            return nx
    return None


def lesson_order(lid):
    """Show the answers in a fixed order per lesson, so the right one is not always A."""
    rot = sum(ord(c) for c in lid) % 3
    return [(rot + i) % 3 for i in range(3)]


def learn_mark_day(st, today=None):
    """Remember which days a lesson was finished (last 60), for the streak on the home page."""
    d = (today or dt.date.today()).isoformat()
    days = [x for x in st.get("days", []) if isinstance(x, str)]
    if d not in days:
        days.append(d)
    st["days"] = sorted(days)[-60:]


def learn_streak(days, today=None):
    """Days in a row with a finished lesson, ending today or yesterday (so it does not reset until a whole day is missed)."""
    have = set(days or [])
    d = today or dt.date.today()
    if d.isoformat() not in have:
        d -= dt.timedelta(days=1)
    n = 0
    while d.isoformat() in have:
        n += 1
        d -= dt.timedelta(days=1)
    return n


def learn_file():
    return udir() / "learn.json"


def learn_read():
    return own_read(learn_file(), {"done": []})


@fn("learn", "Learning paths: short lessons that explain investing and how to use every page", "LEARN · LEARN B2", ticker=False, group="Help")
def learn(t="", a="", raw="", **kw):
    ar = args(a)
    st = learn_read()
    st.setdefault("found", [])
    msg, good, ok_find = "", None, None
    if ar[:1] == ["ANSWER"] and len(ar) >= 3 and ar[1] in LESSON:
        les = LESSON[ar[1]]
        pick = "ABC".find(ar[2][:1])
        order = lesson_order(ar[1])
        good = 0 <= pick < 3 and order[pick] == les[7]
        if good:
            with ulock("learn"):
                st = learn_read()
                st.setdefault("found", [])
                if ar[1] not in st["done"]:
                    st["done"].append(ar[1])
                learn_mark_day(st)
                wjson(learn_file(), st)
            msg = "Correct. Lesson done."
        else:
            msg = f"Not quite. The answer is not {ar[2][:1]}. Read it once more and try again."
        ar = [ar[1]]
    elif ar[:1] == ["MISSION"] and len(ar) >= 2 and ar[1] in LESSON:
        rtoks = str(raw or a or "").split()
        ans = rtoks[-1] if len(rtoks) >= 3 else ""
        ok_find, msg = learn_check(ar[1], ans)
        if ok_find:
            with ulock("learn"):
                st = learn_read()
                st.setdefault("found", [])
                if ar[1] not in st["found"]:
                    st["found"].append(ar[1])
                wjson(learn_file(), st)
        ar = [ar[1]]
    if ar and ar[0] in LESSON:
        les = LESSON[ar[0]]
        lid, title, body, cmd, task, q, opts, right = les
        path = next(p for p in LEARN_PATHS if p[0] == lid[0])
        idx = [x[0] for x in LESSONS if x[0][0] == lid[0]]
        pos = idx.index(lid)
        done, found = lid in st["done"], lid in st.get("found", [])
        x = LESSON_X.get(lid, {})
        blocks = []
        nxt = learn_next(lid, st["done"])
        if good or (done and good is None and ok_find is None):
            if nxt:
                nl = LESSON[nxt]
                blocks.append(table([{"go": f"Next lesson: {nl[1]} →|LEARN {nxt}"}], [("go", "Correct! Lesson done." if good else "You finished this lesson.", "cmdbtn")], ""))
            else:
                blocks.append({"type": "text", "title": "", "text": "That was the last lesson. You have finished every path."})
        blocks.append({"type": "text", "title": title, "text": body})
        if x.get("deep"):
            blocks.append({"type": "text", "title": "Go deeper", "text": x["deep"]})
        f_ = x.get("find")
        if f_:
            blocks.append({"type": "text", "title": "Find it in the terminal" + (" ★ done" if found else ""), "text": f_[1]})
            blocks.append(table([{"go": f"Open {f_[2]}|{f_[2]}"}], [("go", "", "cmdbtn")], ""))
            if f_[0] == "num":
                blocks.append(form(f"LEARN MISSION {lid} {{v}}", [("v", "Your answer", "")], "Check", ""))
            else:
                blocks.append(table([{"go": f"I did it, check|LEARN MISSION {lid} DONE"}], [("go", "", "cmdbtn")], ""))
        else:
            blocks.append({"type": "text", "title": "Try it", "text": task})
        rows = [{"o": f"{'ABC'[i]}. {opts[j]}", "go": f"choose|LEARN ANSWER {lid} {'ABC'[i]}"} for i, j in enumerate(lesson_order(lid))]
        blocks.append(table(rows, [("o", q, "text"), ("go", "", "cmdbtn")], "Quick check" + (" (done)" if done else "")))
        notes = []
        if good is False or ok_find is not None:
            notes.append(msg + (" Now answer the quick check at the bottom to finish the lesson." if ok_find and not done else ""))
        nx = [cmd] + ([f"LEARN {nxt}"] if nxt else []) + ["LEARN"]
        return {"title": f"LEARN {lid}", "sub": f"{path[1]} · lesson {pos + 1} of {len(idx)}", "notes": notes, "blocks": blocks, "next": nx, "set_a": lid,
                "source": "Written for this terminal in plain English. Live numbers come from the same free sources as the rest of the terminal. Education only, not advice."}
    rows = []
    for pid, pname, pdesc in LEARN_PATHS:
        ids = [x[0] for x in LESSONS if x[0][0] == pid]
        n = sum(1 for i in ids if i in st["done"])
        first = next((i for i in ids if i not in st["done"]), ids[0])
        rows.append({"p": pname, "d": pdesc, "n": f"{n} of {len(ids)}", "go": f"{'continue' if 0 < n < len(ids) else 'review' if n == len(ids) else 'start'}|LEARN {first}"})
    total = len(st["done"])
    lrows = [{"id": x[0], "l": x[1], "s": ("Done" if x[0] in st["done"] else "") + (" ★" if x[0] in st.get("found", []) else ""), "_cmd": f"LEARN {x[0]}"} for x in LESSONS]
    k = [kpi("Lessons done", f"{total} of {len(LESSONS)}", "text")]
    return {"title": "LEARN", "sub": "learning paths", "kpis": k,
            "notes": [f"Five short paths, four lessons each, a few minutes a lesson. Each one has a find-it task that sends you somewhere in the terminal for a real number, and one quick question. Find-it tasks done: {len(st.get('found', []))} of {sum(1 for v in LESSON_X.values() if v.get('find'))}."],
            "blocks": [table(rows, [("p", "Path", "text"), ("d", "What you learn", "text"), ("n", "Done", "text"), ("go", "", "cmdbtn")], "Paths"),
                       table(lrows, [("id", "#", "text"), ("l", "Lesson", "text"), ("s", "", "text")], "All lessons")],
            "next": ["PAPER", "HELP"], "source": "Education only, not advice."}


# ---------- LISTS: shared watchlists
def _lists():
    return _gread("shared_lists.json", {})


def unshare(name=None):
    """Take back the lists this person shares: the one with that name, or all of them. How many there were."""
    me = uid() or "local"
    mine = lambda v: v.get("owner") == me and name in (None, v.get("list"))
    if not any(mine(v) for v in _lists().values()):
        return 0
    with glock("shared_lists"):
        L = _lists()
        keep = {k_: v for k_, v in L.items() if not mine(v)}
        wjson(DATA / "shared_lists.json", keep)
    return len(L) - len(keep)


def _open_lists():
    """The shared lists people may see: only of members who have a public name now and are not banned."""
    seen_, bn = set(paper_names().values()), banned()
    return {k_: v for k_, v in _lists().items() if v.get("owner") in seen_ and v.get("owner") not in bn}


def _list_tickers(rec):
    tok = S.USER.set(None if rec["owner"] == "local" else rec["owner"])
    try:
        d = wls_load()
        return [x for x in d["lists"].get(rec["list"], []) if ok_ticker_text(x)]
    finally:
        S.USER.reset(tok)


def ok_ticker_text(x):
    """A watchlist entry that is safe to show on a public page: ticker-shaped, short, and no hidden words."""
    x = str(x or "")
    return (bool(re.fullmatch(r"[A-Z0-9.\-^=]{1,12}", x)) and x.count(".") <= 1 and not re.search(r"\.(COM|NET|ORG|IO|GG|XYZ|APP)$", x)
            and not clean_text(x, "ticker")[1])


@fn("lists", "Shared watchlists: publish yours, browse other members' lists and copy them", "LISTS · LISTS SHARE · LISTS 3 · LISTS COPY 3", ticker=False, group="Community")
def lists(t="", a="", raw="", **kw):
    if hosted() and not uid():
        raise ValueError("Sign in to share or copy watchlists.")
    ar = args(a)
    msg = ""
    me = uid() or "local"
    if ar[:1] == ["NAME"]:
        msg = paper_set_name(ar[1] if len(ar) > 1 else "", raw)
        ar = []
    if ar[:1] == ["SHARE"]:
        no_banned()
        nm = my_name()
        if not nm:
            raise ValueError("Pick a public name first (box below), so people know whose list it is.")
        d = wls_load()
        lname = "-".join(ar[1:])[:20] if len(ar) > 1 else d["active"]
        if lname not in d["lists"]:
            raise ValueError(f"No watchlist called {lname}. Yours: {', '.join(d['lists'])}")
        if len(d["lists"][lname]) < 3:
            raise ValueError("Add at least 3 tickers before sharing a list.")
        if clean_text(lname.replace("-", " "), "name")[1] or _ZW.search(lname) or LINKS.search(lname):
            raise ValueError("Rename that list before sharing it (WL NEW with a new name, then copy your tickers over).")
        with glock("shared_lists"):
            L = _lists()
            mine = [k_ for k_, v in L.items() if v["owner"] == me]
            if any(L[k_]["list"] == lname for k_ in mine):
                msg = f"Your list {lname} is already shared."
            elif len(mine) >= 3:
                raise ValueError("You can share up to 3 lists. Unshare one first.")
            else:
                nid = str(max([int(k_) for k_ in L] or [0]) + 1)
                L[nid] = {"owner": me, "list": lname, "ts": dt.datetime.now().isoformat(timespec="seconds"), "copies": 0}
                wjson(DATA / "shared_lists.json", L)
                msg = f"Shared {lname} as list #{nid}. It updates by itself when you change your watchlist."
        ar = []
    if ar[:1] == ["UNSHARE"] and len(ar) > 1:
        with glock("shared_lists"):
            L = _lists()
            rec = L.get(ar[1])
            if not rec or (rec["owner"] != me and not is_owner()):
                raise ValueError("That is not one of your shared lists.")
            L.pop(ar[1])
            wjson(DATA / "shared_lists.json", L)
        msg, ar = "List unshared.", []
    if ar[:1] == ["COPY"] and len(ar) > 1:
        L = _open_lists()
        rec = L.get(ar[1])
        if not rec:
            raise ValueError("No shared list with that number.")
        tick = _list_tickers(rec)
        names = paper_names()
        owner_nm = next((n_ for n_, u_ in names.items() if u_ == rec["owner"]), "member")
        with ulock("wl"):
            d = wls_load()
            new = f"{owner_nm[:12]}-{rec['list'][:7]}".upper()
            if new in d["lists"]:
                d["lists"][new] = tick[:60]
            elif len(d["lists"]) >= 10:
                raise ValueError("You already have 10 watchlists. Delete one with WL DROP name first.")
            else:
                d["lists"][new] = tick[:60]
            wls_save(d)
        with glock("shared_lists"):
            L = _lists()
            if ar[1] in L and L[ar[1]]["owner"] != me:
                L[ar[1]]["copies"] = L[ar[1]].get("copies", 0) + 1
                wjson(DATA / "shared_lists.json", L)
        msg, ar = f"Copied into your watchlists as {new}. Switch to it on the WL page.", [ar[1]]
    L = _open_lists()
    names = paper_names()
    by_user = {u_: n_ for n_, u_ in names.items()}
    if ar and ar[0] in L:
        rec = L[ar[0]]
        tick = _list_tickers(rec)
        px = closes(tick, "1y") if tick else pd.DataFrame()
        rows = perf_rows(tick, px)
        who = by_user.get(rec["owner"], "a member")
        blocks = [table(rows, [("t", "Ticker", "cmd"), ("name", "Name", "text"), ("last", "Last", "num2"), ("d1", "1D", "spct2"), ("m1", "1M", "spct1"), ("ytd", "YTD", "spct1"),
                               ("y1", "1Y", "spct1")], f"{rec['list']} by {who}")]
        nx = [] if rec["owner"] == me else [f"LISTS COPY {ar[0]}"]
        notes = ([msg] if msg else []) + [f"Shared {rec['ts'][:10]}, {len(tick)} tickers, copied {rec.get('copies', 0)} times. It changes when {who} edits it."]
        if rec["owner"] != me:
            blocks.insert(0, {"type": "text", "text": "Like this list? Copy it into your own watchlists and it becomes yours to change."})
            blocks.insert(1, table([{"x": f"copy this list|LISTS COPY {ar[0]}"}], [("x", "", "cmdbtn")]))
        return {"title": f"LISTS {ar[0]}", "sub": f"shared watchlist · {who}", "notes": notes, "blocks": blocks, "next": nx + ["LISTS", "WL"],
                "source": "Prices from Yahoo Finance. Members' lists are their own picks, not advice."}
    rows = []
    for k_, rec in sorted(L.items(), key=lambda kv: (-kv[1].get("copies", 0), kv[1]["ts"]), reverse=False):
        if rec["owner"] not in by_user:
            continue  # owner left the public board
        try:
            tick = _list_tickers(rec)
        except Exception:
            continue
        rows.append({"id": k_, "who": by_user[rec["owner"]], "list": rec["list"], "n": len(tick), "top": ", ".join(tick[:5]) + (" ..." if len(tick) > 5 else ""),
                     "c": rec.get("copies", 0), "_cmd": f"LISTS {k_}", "x": f"unshare|LISTS UNSHARE {k_}" if rec["owner"] == me or is_owner() else ""})
    d = wls_load()
    blocks = [table(rows[:200], [("id", "#", "text"), ("who", "By", "text"), ("list", "List", "text"), ("n", "Tickers", "num0"), ("top", "Includes", "text"), ("c", "Copies", "num0"),
                                 ("x", "", "cmdbtn")], "Shared by members") if rows else {"type": "text", "title": "Shared by members", "text": "No lists shared yet. Be the first."}]
    if my_name():
        blocks.append(form("LISTS SHARE {list}", [("list", "Which of your lists (blank = " + d["active"] + ")", "")], "Share my list", "Share"))
    else:
        blocks.append(name_form("LISTS", "Pick a public name to share a list"))
    return {"title": "LISTS", "sub": "shared watchlists", "notes": ([msg] if msg else []) + ["Members' watchlists. Click one to see how its stocks are doing, then copy it if you like it. Shared lists show your public name."],
            "blocks": blocks, "next": ["WL", "IDEAS"], "source": "Members' own lists. Not advice."}


# ---------- Moderation helpers: banned members, account age, owner pushes, forgetting a deleted account
REPORT_MIN_DAYS = 3


def banned():
    return _gread("banned.json", {})


def is_banned(u=None):
    u = u or uid() or "local"
    return u in banned()


def no_banned():
    if is_banned():
        raise ValueError("Your account can no longer post, like, report or share here.")


def acct_age_days(u=None):
    """Days since the account was made, from accounts.json. Unknown (local use, old accounts) counts as old."""
    u = u or uid()
    if not u:
        return 999
    c = S.CACHE.get(("acct_created",))
    if not c or time.time() - c[0] > 120:
        m = {}
        for v in (_gread("accounts.json", {}) or {}).values():
            if isinstance(v, dict) and v.get("uid"):
                m[v["uid"]] = v.get("created", "")
        c = (time.time(), m)
        S.CACHE[("acct_created",)] = c
    cr = c[1].get(u, "")
    try:
        return (dt.datetime.now() - dt.datetime.fromisoformat(cr)).days
    except Exception:
        return 999


def owner_push(title, msg):
    """Phone push to the site owner (RT_ALERT_TOPIC), for reports and other things that need a look."""
    topic = os.environ.get("RT_ALERT_TOPIC", "").strip()
    if not topic:
        return
    try:
        _ntfy_count()
        requests.post(f"https://ntfy.sh/{topic}", data=msg[:300].encode("utf-8"), headers={"Title": title, "Tags": "triangular_flag_on_post"}, timeout=10)
    except Exception:
        pass


def forget_user(u):
    """Called when an account is deleted: remove its posts, public name, leaderboard setting, Discord link and shared lists."""
    if not u:
        return
    try:  # first, while it is still known which Discord account was theirs
        import rt_updown
        rt_updown.forget(u)
    except Exception as e:
        loop_log("forget a deleted account's picks", e)
    for lock, name, left in (("ideas", "ideas.json", lambda: [{**x, "likes": [z for z in x.get("likes", []) if z != u]} for x in _ideas() if x.get("u") != u]),
                             ("paper_names", "paper_names.json", lambda: {n_: v for n_, v in paper_names().items() if v != u}),
                             ("paper_share", "paper_share.json", lambda: {k_: v for k_, v in paper_shares().items() if k_ != u}),
                             ("discord_links", "discord_links.json", lambda: {k_: v for k_, v in _dlinks().items() if v != u}),
                             ("shared_lists", "shared_lists.json", lambda: {k_: v for k_, v in _lists().items() if v.get("owner") != u})):
        try:  # one file that cannot be read does not keep the others from being cleaned
            with glock(lock):
                wjson(DATA / name, left())
        except Exception as e:
            loop_log("forget a deleted account", e)
    try:
        import rt_push
        rt_push.forget(u)
    except Exception as e:
        loop_log("forget a deleted account's devices", e)


# ---------- IDEAS: idea posts with the price when posted
IDEA_VIEWS = {"BULL": "Bullish", "BULLISH": "Bullish", "LONG": "Bullish", "BEAR": "Bearish", "BEARISH": "Bearish", "SHORT": "Bearish", "WATCH": "Watching", "WATCHING": "Watching"}
IDEA_DAY = 5
IDEA_LEN = (20, 600)


def _ideas():
    return _gread("ideas.json", [])


def _cell(v):
    """Text that starts like a formula stays text when a spreadsheet opens it."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v


def my_csvs(me):
    """For "Download everything": what this person posted, shared and practiced, as spreadsheets that open on a phone.
    me is the member's id, or None on a computer of their own."""
    import csv
    import io
    import rt_journal_core as J
    out = []

    def sheet_(name, head, rows):
        if not rows:
            return
        b = io.StringIO()
        w = csv.writer(b)
        w.writerow(head)
        w.writerows([[_cell(v) for v in r] for r in rows])
        out.append((name, "\ufeff" + b.getvalue()))

    own, tok = me or "local", S.USER.set(me)
    try:
        sheet_("my_ideas.csv", ["When", "Ticker", "View", "Price then", "Why"],
               [[x.get("ts", ""), x.get("t", ""), x.get("v", ""), x.get("px", ""), x.get("text", "")] for x in _ideas() if x.get("u") == own])
        mine = [x for x in _lists().values() if x.get("owner") == own]
        if mine:
            now = wls_load()["lists"]
            sheet_("my_shared_lists.csv", ["List", "Tickers"], [[x.get("list", ""), " ".join(now.get(x.get("list"), []))] for x in mine])
        p = paper_read(me) if me else paper_read()
        sheet_("my_paper_trades.csv", ["When", "Side", "Ticker", "Shares", "Price", "Value", "Gain on sale"],
               [[x.get("ts", ""), x.get("side", ""), x.get("t", ""), x.get("sh", ""), x.get("px", ""), x.get("value", ""), x.get("realized", "")] for x in (p or {}).get("trades", [])])
        ud = _gread("updown.json", {}).get("rounds") or {}
        sheet_("my_up_or_down_picks.csv", ["Day", "Ticker", "Pick"],
               [[day, t, "Up" if v == "u" else "Down"] for day in sorted(ud) for t, v in ((ud[day].get("p") or {}).get(own) or {}).items()])
        if J.path().exists():
            with J.reading() as con:
                sheet_("my_journal_trades.csv", ["Opened", "Closed", "Account", "Symbol", "Side", "Quantity", "Entry", "Exit", "Fees", "Net", "Setup", "Why", "Note"],
                       [[t["entry_time"], t["exit_time"] or "", t["account"], t["symbol"], t["side"], t["qty"], round(t["entry"], 6), "" if t["exit"] is None else round(t["exit"], 6),
                         round(t["fees"], 2), round(t["net"], 2), t["setup"] or "", t["why"], t["note"]] for t in J.load(con)])
    finally:
        J.let_go()
        S.USER.reset(tok)
    return out


# ------------------------------------------------------------------ MAP: market heatmap (S&P 500, Nasdaq 100, my stocks)
HEAT_SP_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
HEAT_NDX_URL = "https://en.wikipedia.org/wiki/Nasdaq-100"
NDX_FALLBACK = ("ADBE AMD ABNB ALNY GOOGL GOOG AMZN AEP AMGN ADI AAPL AMAT APP ARM ASML ALAB ADSK ADP AXON BKR BKNG AVGO CDNS CTAS CSCO CCEP CMCSA CEG CPRT CRWV "
                "COST CRWD CSX DDOG DXCM FANG DASH EA EXC FAST FER FTNT GEHC GILD HON IDXX INTC INTU ISRG KDP KLAC KHC LRCX LIN LITE MAR MRVL MELI META MCHP MU MSFT "
                "MSTR MDLZ MPWR MNST NBIS NFLX NVDA NXPI ORLY ODFL PCAR PLTR PANW PAYX PYPL PDD PEP QCOM REGN RKLB ROP ROST SNDK STX SHOP SBUX SNPS TMUS TTWO TER "
                "TSLA TXN TRI VRTX WMT WBD WDC WDAY XEL").split()
HEAT_DUP = {"GOOG", "FOX", "NWS"}  # second share classes: Yahoo gives the whole company's value for both, so keep one
HEAT_SECT = {"Information Technology": "Technology", "Technology": "Technology", "Communication Services": "Communication", "Consumer Discretionary": "Consumer Cyclical",
             "Consumer Cyclical": "Consumer Cyclical", "Consumer Staples": "Consumer Defensive", "Consumer Defensive": "Consumer Defensive", "Health Care": "Healthcare",
             "Healthcare": "Healthcare", "Financials": "Financial", "Financial Services": "Financial", "Industrials": "Industrials", "Energy": "Energy",
             "Utilities": "Utilities", "Real Estate": "Real Estate", "Materials": "Materials", "Basic Materials": "Materials"}


def heat_lists():
    """S&P 500 members with their sectors, and Nasdaq 100 members. Refreshed weekly, kept on disk."""
    def load():
        out = {"sp": {}, "ndx": []}
        r = requests.get(HEAT_SP_URL, timeout=20, headers=UA)
        r.raise_for_status()
        import io as _io
        df = pd.read_csv(_io.StringIO(r.text))
        for _, row in df.iterrows():
            t_ = str(row["Symbol"]).strip().upper().replace(".", "-")
            out["sp"][t_] = {"n": str(row.get("Security", t_)), "s": HEAT_SECT.get(str(row.get("GICS Sector", "")), "Other")}
        try:
            import io as _io
            h = requests.get(HEAT_NDX_URL, timeout=20, headers={"User-Agent": "Mozilla/5.0 (research-terminal)"}).text
            for tb in pd.read_html(_io.StringIO(h)):
                col = next((c for c in tb.columns if str(c).strip().lower() in ("ticker", "symbol")), None)
                if col is not None and 90 <= len(tb) <= 110:
                    out["ndx"] = [str(x).strip().upper().replace(".", "-") for x in tb[col]]
                    break
        except Exception as e:
            loop_log("map ndx list", e)
        if not out["ndx"]:
            out["ndx"] = list(NDX_FALLBACK)
        return out
    return cached(("heat_lists",), 7 * 86400, load, disk=True, swr=30 * 86400)


def heat_meta_read():
    return _gread("heat_meta.json", {})


def heat_meta_fill(tickers, limit=12):
    """Look up company value (as shares, so it follows the price), sector and name for tickers that are missing or older than a week."""
    meta = heat_meta_read()
    now = time.time()
    todo = [t_ for t_ in tickers if now - meta.get(t_, {}).get("at", 0) > 7 * 86400][:limit]
    if not todo:
        return 0
    got = {}
    t0 = time.time()
    for t_ in todo:
        if time.time() - t0 > 25:  # never hold up the alerts loop for long
            break
        try:
            i = info(t_)
            cap, px = num(i.get("marketCap")), num(i.get("currentPrice")) or num(i.get("regularMarketPrice")) or num(i.get("previousClose"))
            old, whole = meta.get(t_, {}), bool(cap and px)  # not whole: keep what we had and look again in two hours
            got[t_] = {"sh": cap / px if whole else old.get("sh"), "s": HEAT_SECT.get(i.get("sector") or "", old.get("s") or "Other"),
                       "n": i.get("shortName") or i.get("longName") or old.get("n") or t_, "at": now if whole else now - 7 * 86400 + 7200}
        except Exception as e:
            got[t_] = {**meta.get(t_, {}), "at": now - 6 * 86400}  # try again in a day
            loop_log(f"map meta {t_}", e)
    with glock("heat_meta"):
        meta = heat_meta_read()
        meta.update(got)
        wjson(DATA / "heat_meta.json", meta)
    return len(got)


def heat_jobs():
    """Background: fill company values for the S&P 500 and Nasdaq 100, a dozen per run."""
    if time.time() - S.CACHE.get(("heat_job",), (0, 0))[0] < 50 or yahoo_resting():
        return
    S.CACHE[("heat_job",)] = (time.time(), 0)
    L = heat_lists()
    uni = [t_ for t_ in list(L["sp"]) + L["ndx"] if t_ not in HEAT_DUP]
    meta = heat_meta_read()
    first = sum(1 for t_ in uni if meta.get(t_, {}).get("sh")) < len(uni) * 0.9
    heat_meta_fill(list(dict.fromkeys(uni)), limit=25 if first else 12)


def _heat_color(c):
    """Red to grey to green, full color at 3%, like the usual market maps."""
    if c is None:
        return "#3a3d46"
    x = max(-1.0, min(1.0, c / 3.0))
    base, up, dn = (65, 69, 84), (48, 204, 90), (246, 53, 56)
    tgt = up if x > 0 else dn
    a = abs(x) ** 0.8
    return "#%02x%02x%02x" % tuple(int(base[i] + (tgt[i] - base[i]) * a) for i in range(3))


def heat_build(which, limit=None):
    """Market map data. The shared maps (S&P 500, Nasdaq 100) are cached for everyone and refreshed in the background."""
    if which == "MY":
        return _heat_build(which, limit)
    return cached(("heat2", which, limit), 90, lambda: _heat_build(which, limit), disk=True, swr=1800)


def _heat_build(which, limit=None):
    L = heat_lists()
    meta = heat_meta_read()
    if which == "NDX":
        uni, title = [t_ for t_ in L["ndx"] if t_ not in HEAT_DUP], "Nasdaq 100"
    elif which == "MY":
        mine = []
        try:
            mine += list(wl_all())
        except Exception:
            pass
        try:
            p = paper_read(uid()) if uid() else paper_read()
            mine += list((p or {}).get("pos", {}))
        except Exception:
            pass
        uni = [t_ for t_ in dict.fromkeys(x.upper() for x in mine) if paper_ok_ticker(t_)][:80]
        title = "My stocks"
        heat_meta_fill(uni, limit=15)
        meta = heat_meta_read()
    else:
        uni, title = [t_ for t_ in L["sp"] if t_ not in HEAT_DUP], "S&P 500"
    if not uni:
        return {"title": title, "rows": [], "sect": [], "ready": 0, "of": 0}
    have = [t_ for t_ in uni if meta.get(t_, {}).get("sh")]  # only download prices for companies whose value is known
    if not have:
        return {"title": title, "rows": [], "sect": [], "ready": 0, "of": len(uni)}
    Q = yahoo_quotes(have) if len(have) > 20 else {}
    left = [t_ for t_ in have if t_ not in Q or Q[t_][1] is None]
    c = closes(left, "5d") if left else pd.DataFrame()
    rows = []
    for t_ in have:
        m_ = meta.get(t_, {})
        if t_ in Q and Q[t_][1] is not None:
            last, prev = Q[t_][0], Q[t_][0] / (1 + Q[t_][1] / 100) if Q[t_][1] > -99.9 else None
        else:
            if t_ not in c.columns:
                continue
            col = c[t_].dropna()
            if len(col) < 2:
                continue
            last, prev = float(col.iloc[-1]), float(col.iloc[-2]) if t_ not in c.attrs.get("was", ()) else None  # an old price has no move of today
        sp = L["sp"].get(t_, {})
        rows.append({"t": t_, "n": sp.get("n") or m_.get("n") or t_, "s": sp.get("s") or m_.get("s") or "Other",
                     "cap": m_["sh"] * last, "chg": (last / prev - 1) * 100 if prev else None, "px": last})
    rows.sort(key=lambda r: -r["cap"])
    if limit:
        rows = rows[:limit]
    sect = {}
    for r in rows:
        d = sect.setdefault(r["s"], [0.0, 0.0])
        d[0] += r["cap"]
        d[1] += r["cap"] * (r["chg"] or 0)
    sl = sorted(({"s": k_, "cap": v[0], "chg": v[1] / v[0] if v[0] else None} for k_, v in sect.items()), key=lambda x: -x["cap"])
    return {"title": title, "rows": rows, "sect": sl, "ready": len(rows), "of": len(uni), "at": time.time()}


def heat_chart(H, h=640):
    rows, sl = H["rows"], H["sect"]
    root = H["title"]
    tot = sum(r["cap"] for r in rows) or 1
    totchg = sum(r["cap"] * (r["chg"] or 0) for r in rows) / tot
    sg = lambda v: "" if v is None else f"{'+' if v >= 0 else '−'}{abs(v):.2f}%"
    ids = [root] + ["S:" + x["s"] for x in sl] + [r["t"] for r in rows]
    labels = [root] + [x["s"] for x in sl] + [r["t"] for r in rows]
    parents = [""] + [root] * len(sl) + ["S:" + r["s"] for r in rows]
    values = [0] + [0] * len(sl) + [round(r["cap"]) for r in rows]
    chg = [totchg] + [x["chg"] for x in sl] + [r["chg"] for r in rows]
    names = [root] + [x["s"] for x in sl] + [r["n"] for r in rows]
    return {"type": "chart", "kind": "heat", "h": h, "title": "",
            "traces": [{"type": "treemap", "ids": ids, "labels": labels, "parents": parents, "values": values, "branchvalues": "remainder",
                        "marker": {"colors": [_heat_color(x) for x in chg], "line": {"width": 1, "color": "#0b0d14"}, "pad": {"t": 22, "l": 2, "r": 2, "b": 2}},
                        "customdata": [[sg(x), n_] for x, n_ in zip(chg, names)],
                        "texttemplate": "<b>%{label}</b><br>%{customdata[0]}", "textposition": "middle center",
                        "hovertemplate": "<b>%{label}</b> %{customdata[1]}<br>%{customdata[0]}<extra></extra>",
                        "textfont": {"color": "#ffffff", "family": "Inter, Segoe UI, Arial"}, "insidetextfont": {"color": "#ffffff"},
                        "outsidetextfont": {"color": "#e8eaf0", "size": 12}, "pathbar": {"visible": True, "thickness": 22},
                        "tiling": {"pad": 1}, "root": {"color": "rgba(0,0,0,0)"}, "sort": True}],
            "layout": {"margin": {"l": 0, "r": 0, "t": 0, "b": 0}, "paper_bgcolor": "rgba(0,0,0,0)"}}


@fn("map", "Market map: every stock as a box sized by company value and colored by today's move. S&P 500, Nasdaq 100 or your own stocks",
    "MAP · MAP NDX · MAP MY", ticker=False, group="Markets")
def market_map(t="", a="", **kw):
    ar = args(a)
    which = ar[0] if ar and ar[0] in ("SP", "NDX", "MY", "HOME") else "SP"
    if which == "MY" and hosted() and not uid():
        raise ValueError("Sign in to see a map of your own stocks.")
    H = heat_build("SP" if which == "HOME" else which, limit=150 if which == "HOME" else None)
    rows = H["rows"]
    if source_down() and time.time() - H.get("at", 0) > 300 and H.get("at"):
        _note_age(H["at"], 60, stale=True)
    out = {"title": "MAP", "sub": H["title"] + " market map", "set_a": "" if which in ("SP", "HOME") else which,
           "next": [x for x in ("MAP", "MAP NDX", "MAP MY") if x != ("MAP" if which in ("SP", "HOME") else "MAP " + which)] + ["MKT", "BREADTH"],
           "source": "Prices from Yahoo (close to real time in the session). Company values from Yahoo, refreshed weekly. S&P 500 list and sectors: datasets/s-and-p-500-companies (GICS). Nasdaq 100 list: Wikipedia."}
    out["sect"] = [{"s": x["s"], "chg": x["chg"]} for x in H["sect"]]
    if not rows:
        if which == "MY":
            out.update(kpis=[], notes=["Add stocks to a watchlist or make a practice trade, and they show up here."], blocks=[])
        else:
            out.update(kpis=[], notes=[f"The map is being built: company values load in the background, about 25 a minute ({H['ready']} of {H['of']} so far). Check back in a little while."], blocks=[])
        return out
    up_ = sum(1 for r in rows if (r["chg"] or 0) > 0)
    dn_ = sum(1 for r in rows if (r["chg"] or 0) < 0)
    best = max(H["sect"], key=lambda x: x["chg"] or -99)
    worst = min(H["sect"], key=lambda x: x["chg"] if x["chg"] is not None else 99)
    mover = max(rows, key=lambda r: abs(r["chg"] or 0))
    out["kpis"] = [kpi("Up / down", f"{up_} / {dn_}", "text")] + ([kpi("Best sector", f"{best['s']} {best['chg']:+.2f}%", "text"),
                   kpi("Worst sector", f"{worst['s']} {worst['chg']:+.2f}%", "text")] if len(H["sect"]) > 1 else []) + [kpi("Biggest mover", f"{mover['t']} {mover['chg']:+.2f}%", "text")]
    notes = ["Box size is the company's value, color is the move since the last close. Tap a sector to zoom in, tap the name at the top to go back, tap a stock to open it."]
    if not market_open():
        notes.append("The market is closed, so this shows the last session's moves.")
    if H["ready"] < H["of"] and which != "MY":
        notes.append(f"{H['ready']} of {H['of']} companies loaded so far. The rest fill in over the next few minutes.")
    out["notes"] = notes
    out["blocks"] = [heat_chart(H, h=380 if which == "HOME" else 660)]
    return out


# ------------------------------------------------------------------ Phone layout (beta): compact data for the stock sheet and the Markets tab
def _big(v):
    if v is None:
        return None
    a = abs(v)
    return f"{v / 1e12:.2f}T" if a >= 1e12 else f"{v / 1e9:.1f}B" if a >= 1e9 else f"{v / 1e6:.0f}M" if a >= 1e6 else f"{v:,.0f}"


@fn("sheet", "Phone stock sheet: quote, key numbers, scorecard, your paper position, member ideas and sales by year in one call", "", hidden=True)
def sheet(t="", full="", **kw):
    """full=1: also the last years of sales and profit, the 52-week range, three headlines, what members wrote and your cash (computer Summary)."""
    ask = str(t or "").upper().strip()
    if re.fullmatch(r"[A-Z][A-Z.\-]{0,5}", ask):  # looks like a ticker: fetch its price, summary and sales side by side, not one after another
        ahead(("quote", ask), lambda: quote(ask))
        ahead(("sales", ask), lambda: sales_by_year(ask))
        if full:
            ahead(("news", ask), lambda: news_raw(ask))
    t = resolve(t) if t else T(t)
    q = quote(t)
    out = {"t": t, "ctx": t, "name": q.get("name") or t, "exch": q.get("exch") or "", "type": q.get("type") or "", "q": q, "stats": []}
    try:
        m = metrics(t)
        i = info(t) or {}
        vol = num(i.get("regularMarketVolume")) or num(i.get("volume"))
        nd = None
        if m.get("debt") is not None and m.get("ebitda") and m["ebitda"] > 0:
            nd = (m["debt"] - (m.get("cash") or 0)) / m["ebitda"]
        ed = None
        try:
            ts = i.get("earningsTimestampStart") or i.get("earningsTimestamp")
            if ts and float(ts) > time.time() - 86400:
                ed = dt.datetime.fromtimestamp(float(ts), dt.timezone.utc).strftime("%b %-d")
        except Exception:
            pass
        if i.get("longBusinessSummary"):
            out["biz"] = str(i["longBusinessSummary"])[:900]
        st = [("Market cap", _big(m.get("mcap"))), ("P/E", f"{m['pe']:.1f}" if m.get("pe") and m["pe"] > 0 else None),
              ("52-week range", f"{m['lo']:,.0f} to {m['hi']:,.0f}" if m.get("lo") and m.get("hi") and m["hi"] >= 20 else (f"{m['lo']:.2f} to {m['hi']:.2f}" if m.get("lo") and m.get("hi") else None)),
              ("Volume", _big(vol)), ("Net debt / EBITDA", "net cash" if nd is not None and nd < 0 else (f"{nd:.1f}x" if nd is not None else None)), ("Next earnings", ed),
              ("Dividend yield", f"{m['dy']:.2f}%" if m.get("dy") else None), ("Sector", m.get("sector"))]
        if (out["type"] or "") in ("ETF", "MUTUALFUND"):  # a fund has no profit and no debt of its own
            out["fund"] = fund_facts(t)
            st = fund_stats(out["fund"], full) + [x for x in st if x[0] in ("52-week range", "Volume")]
        f2 = lambda v: None if v is None else (f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.2f}")
        op, dh, dl, pc, a50, a200 = (num(i.get(k_)) for k_ in ("regularMarketOpen", "dayHigh", "dayLow", "regularMarketPreviousClose", "fiftyDayAverage", "twoHundredDayAverage"))
        st += [("Open", f2(op)), ("Day range", f"{f2(dl)} to {f2(dh)}" if dl and dh else None), ("Previous close", f2(pc)), ("50-day average", f2(a50)), ("200-day average", f2(a200))]
        out["stats"] = [{"l": a_, "v": b_} for a_, b_ in st if b_][:20 if full else 6]
    except Exception as e:
        loop_log("sheet stats", e)
    if (out["type"] or "EQUITY") == "EQUITY":
        fin = cur_iso((info(t) or {}).get("financialCurrency"))
        out["cur"] = "" if fin in ("", "USD") else cur_words(fin)  # the currency of sales and profit, in words, when it is not dollars
        try:
            sc = score(t)
            rows = sc["blocks"][0]["rows"]
            use = [r for r in rows if r["s"] != "n/a"]
            out["score"] = {"pass": sum(1 for r in use if r["s"] == "OK"), "n": len(use),
                            "items": [{"l": r["c"].split(":")[0], "s": r["s"], "r": r["r"]} for r in rows]}
        except Exception as e:
            loop_log("sheet score", e)
        try:
            inc = sales_by_year(t)
            ys = sorted(k_ for k_, v in inc.items() if v)[-4:]
            if len(ys) >= 2:
                g = (inc[ys[-1]] / inc[ys[-2]] - 1) * 100 if inc[ys[-2]] else None
                out["rev"] = {"rows": [{"y": y[:4], "v": inc[y]} for y in ys], "last": _big(inc[ys[-1]]), "g": g}
        except Exception as e:
            loop_log("sheet rev", e)
    if uid() or not hosted():
        try:
            p = paper_read(uid()) if uid() else paper_read()
            ps = (p or {}).get("pos", {}).get(t)
            if ps and q.get("last"):
                val = ps["sh"] * q["last"]
                cost = ps["sh"] * ps["cost"]
                out["pos"] = {"sh": ps["sh"], "cost": ps["cost"], "val": val, "pl": val - cost, "plpct": (val / cost - 1) * 100 if cost else None}
        except Exception as e:
            loop_log("sheet pos", e)
    try:
        bn = banned()
        L = [x for x in _ideas() if x.get("t") == t and not x.get("hidden") and x.get("u") not in bn]
        if L:
            bull = [x for x in L if x.get("v") == "Bullish"]
            bear = [x for x in L if x.get("v") == "Bearish"]
            judged = right = 0
            for x in bull + bear:
                if q.get("last") and x.get("px"):
                    r_ = (q["last"] / x["px"] - 1) * 100
                    if abs(r_) >= 1:
                        judged += 1
                        right += 1 if (r_ > 0) == (x["v"] == "Bullish") else 0
            out["ideas"] = {"bull": len(bull), "bear": len(bear), "watch": len(L) - len(bull) - len(bear), "judged": judged, "right": right}
            if full:
                out["posts"] = [{"name": x.get("name", ""), "v": x.get("v", ""), "text": str(x.get("text", ""))[:220], "ts": x.get("ts", ""),
                                 "ret": (q["last"] / x["px"] - 1) * 100 if q.get("last") and x.get("px") else None} for x in L[::-1][:2]]
    except Exception as e:
        loop_log("sheet ideas", e)
    if full:
        sheet_more(t, out)
    return out


def sheet_more(t, out):
    try:
        i = info(t) or {}
        out["lo"], out["hi"] = num(i.get("fiftyTwoWeekLow")), num(i.get("fiftyTwoWeekHigh"))
        v, av = num(i.get("regularMarketVolume")) or num(i.get("volume")), num(i.get("averageVolume")) or num(i.get("averageDailyVolume3Month"))
        out["volx"] = v / av if v and av else None
        out["biz"] = str(i.get("longBusinessSummary") or "")[:900]
    except Exception as e:
        loop_log("sheet more", e)
    if (out.get("type") or "EQUITY") == "EQUITY":
        try:
            inc = income_by_year(t)
            ys = sorted(k_ for k_, v in inc.items() if v and v[0])[-5:]
            out["inc"] = [{"y": y[:4], "v": inc[y][0], "p": inc[y][1]} for y in ys]
        except Exception as e:
            loop_log("sheet income", e)
    try:
        out["news"] = news_top(t)
    except Exception as e:
        loop_log("sheet news", e)
    if uid() or not hosted():
        try:
            p = paper_read(uid()) if uid() else paper_read()
            out["cash"] = (p["cash"] - paper_reserved(p)) if p else PAPER_START
        except Exception as e:
            loop_log("sheet cash", e)


@fn("line", "Phone stock sheet: closing prices only, for the small chart", "", hidden=True)
def line(t="", period="", **kw):
    """Five years of daily closes in one small answer (the phone cuts 1M, 3M, YTD, 1Y and 5Y out of it without asking again),
    or today's and this week's prices for 1D and 5D."""
    t = T(t)
    period = str(period or "").upper()
    if period in INTRA:
        p, i = INTRA[period]
        df = cached(("hist", t, p, i), 60, lambda: yft(t).history(period=p, interval=i, auto_adjust=False).rename(columns=str.lower)).dropna(subset=["close"])
        x = [d.strftime("%Y-%m-%d %H:%M") for d in df.index]
    else:
        df, _src = daily(t, 5)
        x = [d.strftime("%Y-%m-%d") for d in df.index]
    if df.empty:
        raise ValueError(f"No price data for {t}")
    return {"t": t, "x": x, "y": [round(float(v), 4) for v in df["close"]], "cut": DAILY_DAYS}


@fn("ptab", "Phone Trade tab: your paper account, positions, open orders and recent trades in one call", "", ticker=False, hidden=True)
def ptab(**kw):
    if hosted() and not uid():
        return {"signed": False}
    try:
        paper()  # fills any waiting orders the same way the full page does
    except Exception as e:
        loop_log("ptab fill", e)
    p = paper_read() or paper_new()
    px = paper_prices(p["pos"])
    val = paper_value(p, px)
    pos = []
    for t_, v in sorted(p["pos"].items(), key=lambda kv: -(kv[1]["sh"] * (px.get(kv[0]) or kv[1]["cost"]))):
        price = px.get(t_)
        pos.append({"t": t_, "sh": v["sh"], "cost": v["cost"], "px": price, "mv": v["sh"] * (price or v["cost"]),
                    "pnl": (price - v["cost"]) * v["sh"] if price else None, "pnlp": (price / v["cost"] - 1) * 100 if price and v["cost"] else None})
    me = next((n_ for n_, u_ in paper_names().items() if u_ == (uid() or "local")), None)
    rows = (_paper_board_read() or {}).get("rows", [])
    rank = next((i + 1 for i, r in enumerate(rows) if me and r["name"] == me), None)
    return {"signed": True, "log": [{"d": x[0], "w": x[1]} for x in p.get("log", [])[-10:]][::-1], "val": val, "ret": (val / p["start"] - 1) * 100, "gain": val - p["start"], "cash": p["cash"], "name": me, "share": paper_share(), "words": share_words(p), "rank": rank, "of": len(rows), "open": market_open(),
            "hist": [[str(x[0])[:10], round(float(x[1]), 2)] for x in p.get("hist", [])[-250:]], "pos": pos, "orders": [{"id": o["id"], "side": o["side"], "t": o["t"], "sh": o["sh"], "limit": o.get("limit"), "usd": o.get("usd")} for o in p["orders"]], "size": paper_size(p),
            "trades": [{"ts": x["ts"][:10], "side": x["side"], "t": x["t"], "sh": x["sh"], "px": x["px"]} for x in p["trades"][-20:]][::-1]}


@fn("cfeed", "Phone Community tab: member ideas as a feed with how each has done, and the top of the leaderboard", "", ticker=False, hidden=True)
def cfeed(**kw):
    me = uid() or "local"
    bn = banned()
    L = [x for x in _ideas() if not x.get("hidden") and x.get("u") not in bn][-40:][::-1]
    px = paper_prices({x["t"] for x in L})
    feed = []
    for x in L:
        now = px.get(x["t"])
        feed.append({"id": x["id"], "name": x.get("name", ""), "t": x["t"], "v": x.get("v", ""), "text": str(x.get("text", "")), "ts": x.get("ts", ""),
                     "ret": (now / x["px"] - 1) * 100 if now and x.get("px") else None, "likes": len(x.get("likes", [])), "liked": me in x.get("likes", []), "mine": x.get("u") == me})
    rows = (_paper_board_read() or {}).get("rows", [])
    try:
        nm = my_name()
    except Exception:
        nm = None
    return {"signed": bool(uid()) or not hosted(), "name": nm, "feed": feed, **({"share": paper_share(), "words": share_words()} if uid() or not hosted() else {}),
            "board": [{"name": r["name"], "ret": r["ret"], **({"open": 1} if r.get("pos") is not None else {})} for r in rows[:25]], "traders": len(rows)}


MHUB_IDX = ["^GSPC", "^NDX", "^DJI", "^RUT", "^VIX", "^TNX", "DX-Y.NYB", "CL=F", "GC=F", "BTC-USD"]


@fn("mhub", "Phone Markets tab: index cards with small charts, sector moves and what the prediction markets are watching", "", ticker=False, hidden=True)
def mhub(**kw):
    def load():
        px = closes(MHUB_IDX + MKT_GROUPS["Sectors"], "3mo")
        idx = []
        for nm in MHUB_IDX:
            if nm not in px:
                continue
            s_ = px[nm].dropna()
            if len(s_) < 2:
                continue
            tail = [round(float(v), 4) for v in s_.iloc[-30:]]
            idx.append({"t": nm, "name": NICE.get(nm, nm), "last": float(s_.iloc[-1]), "chg": ret(s_, 1), "sp": tail})
        sec = sorted([{"t": r["t"], "name": r["name"] or r["t"], "chg": r["d1"]} for r in perf_rows(MKT_GROUPS["Sectors"], px) if r["d1"] is not None], key=lambda r: -r["chg"])
        return {"idx": idx, "sec": sec}

    def odds_titles():  # titles only: the odds themselves are shown by Polymarket's own widgets on the ODDS page
        ev, today, seen = [], dt.date.today().isoformat(), set()
        for topic, qs in ODDS_TOPICS.items():
            for q_, must in qs[:1]:
                for e in poly_events(q_, must):
                    if e["slug"] in seen or (e["end"] and e["end"] < today) or max((m_["yes"] or 0) for m_ in e["markets"]) >= 0.98:
                        continue
                    seen.add(e["slug"])
                    ev.append({"title": e["title"], "end": e["end"], "topic": topic, "vol": e["vol"]})
        return [{"title": e["title"], "end": e["end"], "topic": e["topic"]} for e in sorted(ev, key=lambda e: -e["vol"])[:4]]
    out = dict(cached(("mhub",), 60, load, swr=600))
    out["odds"] = []
    if time.time() - S.CACHE.get(("mhubodds_fail",), (0, 0))[0] > 60:
        try:
            out["odds"] = cached(("mhubodds",), 900, odds_titles, swr=6 * 3600)
        except Exception as e:
            S.CACHE[("mhubodds_fail",)] = (time.time(), 0)
            loop_log("mhub odds", e)
    return out


def _today_mood():
    """S&P 500 and Nasdaq 100 day moves (via SPY and QQQ) for the greeting line."""
    def load():
        out = {}
        for t_, nm in (("SPY", "S&P 500"), ("QQQ", "Nasdaq 100")):
            try:
                q = quote(t_)
                if q.get("chg") is not None:
                    out[nm] = round(q["chg"], 2)
            except Exception:
                pass
        return out
    return cached(("today_mood",), 60, load)


@fn("today", "Home page summary: market mood, your paper account, your next lesson and the top idea", "", ticker=False, hidden=True)
def today(**kw):
    out = {"mood": _today_mood(), "signed": bool(uid()) or not hosted()}
    if not out["signed"]:
        return out
    me = uid() or "local"
    # paper account
    try:
        p = paper_read(uid()) if uid() else paper_read()
        if p and p.get("trades"):
            px = paper_prices(p["pos"])
            val = paper_value(p, {k_: v_ for k_, v_ in px.items() if v_})
            nm = next((n_ for n_, u_ in paper_names().items() if u_ == me), None)
            rows = (_paper_board_read() or {}).get("rows", [])
            rank = next((i + 1 for i, r in enumerate(rows) if nm and r["name"] == nm), None)
            out["paper"] = {"val": val, "ret": (val / p["start"] - 1) * 100, "n": len(p["pos"]), "rank": rank, "of": len(rows), "name": nm, "share": paper_share()}
        else:
            out["paper"] = {"none": True, "share": paper_share(), "start": (p or {}).get("start", PAPER_START)}
    except Exception as e:
        loop_log("today paper", e)
    # lessons
    try:
        st = learn_read()
        done = st.get("done", [])
        ids = [x[0] for x in LESSONS]
        nx = next((i_ for i_ in ids if i_ not in done), None)
        out["learn"] = {"next": nx, "title": LESSON[nx][1] if nx else "", "done": len(done), "of": len(ids), "streak": learn_streak(st.get("days", []))}
    except Exception as e:
        loop_log("today learn", e)
    # top idea this week
    try:
        bn = banned()
        cut = (dt.datetime.now() - dt.timedelta(days=7)).isoformat(timespec="seconds")
        L = [x for x in _ideas() if x.get("ts", "") >= cut and not x.get("hidden") and x.get("u") not in bn]
        if L:
            x = max(L, key=lambda x: (len(x.get("likes", [])), x["ts"]))
            now = paper_price(x["t"])
            out["idea"] = {"t": x["t"], "v": x.get("v", ""), "name": x.get("name", ""), "text": str(x.get("text", ""))[:140], "likes": len(x.get("likes", [])),
                           "ret": (now / x["px"] - 1) * 100 if now and x.get("px") else None}
    except Exception as e:
        loop_log("today idea", e)
    return out


HOLIDAY_NAMES = {"01-01": "New Year's Day", "06-19": "Juneteenth", "06-18": "Juneteenth", "07-03": "Independence Day", "07-04": "Independence Day", "07-05": "Independence Day",
                 "12-24": "Christmas", "12-25": "Christmas"}


def _holiday_name(d):
    m, w = d.month, d.isoformat()[5:]
    return HOLIDAY_NAMES.get(w) or {1: "Martin Luther King Jr. Day", 2: "Presidents' Day", 3: "Good Friday", 4: "Good Friday", 5: "Memorial Day", 9: "Labor Day", 11: "Thanksgiving"}.get(m, "a holiday")


def next_events(n=5):
    """What is coming up: market holidays, the big economic reports, Fed days and earnings of your own stocks."""
    ev, _missing, today = cal_events()
    near = (dt.date.fromisoformat(today) + dt.timedelta(days=21)).isoformat()
    rows = [{"d": e["d"], "tm": e.get("tm", ""), "w": e["w"], "go": e.get("go") or "CAL"} for e in ev
            if e["i"] == 3 or e.get("me") or (e["k"] in ("Closed", "Early") and e["d"] <= near)]
    return sorted(rows, key=lambda r: (r["d"], r["tm"] != "", r["tm"]))[:n]


def now_or_next(key, ttl, f):
    """cached(), except that a page which may show its last copy does not wait for this part: it raises LookupError, the part is fetched
    behind the page and comes with the page's second answer."""
    if _fast_on():
        h = _peek(key)
        if not h or not (time.time() - h[0] < ttl or _fast_ok(h[0], ttl, key)):
            _refresh_bg(key, f, None, ttl)
            _note_old()
            raise LookupError("comes a moment later")
    return cached(key, ttl, f)


def soon(key, ttl, f, wait=1.5, swr=6 * 3600):
    """cached(), but a very first load that takes longer than a moment does not hold up the page: it gets None and asks again."""
    if S.CACHE.get(key) or _hot_get(key):
        return cached(key, ttl, f, swr=swr)
    ahead(("soon",) + key, lambda: cached(key, ttl, f, swr=swr))
    end = time.time() + wait
    while time.time() < end:
        hit = S.CACHE.get(key)
        if hit:
            return hit[1]
        if _failed(key):
            return None
        time.sleep(0.04)
    _note_old()
    return None


@fn("home2", "Computer Home: today, plus what is coming up, the open questions people bet on, your account's line and the top of the board", "", ticker=False, hidden=True)
def home2(**kw):
    mine = tuple(sorted(n_ for n_ in dict.fromkeys(port_tickers() + wl_all()) if not any(ch in n_ for ch in "^="))[:30])
    ahead(("nextev",) + mine, lambda: cached(("nextev",) + mine, 1800, next_events, swr=6 * 3600))
    out = today()
    try:
        out["odds"] = [o["title"] for o in (mhub() or {}).get("odds") or [] if o.get("title")]
    except Exception as e:
        loop_log("home2 odds", e)
        out["odds"] = []
    try:
        out["next"] = soon(("nextev",) + mine, 1800, next_events)
    except Exception as e:
        loop_log("home2 next", e)
        out["next"] = None
    try:
        out["board"] = [{"name": r["name"], "ret": r["ret"]} for r in (_paper_board_read() or {}).get("rows", [])[:3]]
        p = (paper_read(uid()) if uid() else paper_read()) if out.get("signed") else None
        if p and len(p.get("hist", [])) >= 2:
            out["line"] = [round(float(x[1]), 2) for x in p["hist"][-60:]] + ([round(out["paper"]["val"], 2)] if (out.get("paper") or {}).get("val") else [])
    except Exception as e:
        loop_log("home2 board", e)
    return out


@fn("ideas", "Idea posts: members' stock ideas, with how each one has done since it was posted", "IDEAS · IDEAS NVDA · IDEAS POST NVDA BULL your reason · IDEAS TOP · IDEAS MINE",
    ticker=False, group="Community")
def ideas(t="", a="", raw="", **kw):
    if hosted() and not uid():
        raise ValueError("Sign in to read and post ideas.")
    ar = args(a)
    me = uid() or "local"
    msg = ""
    if ar[:1] == ["NAME"]:
        msg = paper_set_name(ar[1] if len(ar) > 1 else "", raw)
        ar = []
    if ar[:1] in (["POST"], ["LIKE"], ["REPORT"]):
        no_banned()
    if ar[:1] == ["POST"]:
        nm = my_name()
        if not nm:
            raise ValueError("Pick a public name first (box below), so people know who posted.")
        if len(ar) < 4:
            raise ValueError("Usage: IDEAS POST NVDA BULL then your reason (BULL, BEAR or WATCH).")
        tk, vw = ar[1], IDEA_VIEWS.get(ar[2])
        if not vw:
            raise ValueError("Say BULL, BEAR or WATCH after the ticker.")
        if not paper_ok_ticker(tk):
            raise ValueError(f"{tk}: ideas are for US stocks and ETFs.")
        words = str(raw or "").split()
        text = " ".join(words[3:]) if len(words) > 3 else " ".join(ar[3:]).lower()
        text = re.sub(r"[\x00-\x1f<>]", " ", text).strip()
        if not IDEA_LEN[0] <= len(text) <= IDEA_LEN[1]:
            raise ValueError(f"Write your reason in {IDEA_LEN[0]} to {IDEA_LEN[1]} characters.")
        text, prob = clean_text(text)
        if LINKS.search(text):  # only now: hidden letters inside a link are gone
            raise ValueError("Links are not allowed in ideas. Say it in your own words.")
        if prob:
            raise ValueError(prob)
        try:
            px0 = paper_price(tk)
        except Exception:
            px0 = None
        if not px0:
            raise ValueError(f"Could not get a price for {tk}. Check the ticker.")
        live = market_open() and not first_minute()  # otherwise its price is the next opening price, like an order in the paper account
        with glock("ideas"):
            L = _ideas()
            today = dt.datetime.now().date().isoformat()
            if sum(1 for x in L if x["u"] == me and x["ts"][:10] == today) >= IDEA_DAY:
                raise ValueError(f"You can post {IDEA_DAY} ideas a day. Come back tomorrow.")
            if any(x["u"] == me and x["t"] == tk and x["text"] == text for x in L[-50:]):
                return ideas(a="MINE")
            nid = max([x["id"] for x in L] or [0]) + 1
            L.append({"id": nid, "u": me, "name": nm, "t": tk, "v": vw, "text": text, "ts": dt.datetime.now().isoformat(timespec="seconds"),
                      **({"px": px0} if live else {"px": None, "wait": 1}), "likes": []})
            wjson(DATA / "ideas.json", L[-3000:])
        msg, ar = (f"Posted. {tk} was {px0:,.2f} when you posted; the page tracks it from here." if live else
                   f"Posted. The market is closed, so the page tracks {tk} from its next opening price."), []
    if ar[:1] == ["REPORT"] and len(ar) > 1 and num(ar[1]):
        iid = int(num(ar[1]))
        with glock("ideas"):
            L = _ideas()
            x = next((y for y in L if y["id"] == iid), None)
            if not x:
                raise ValueError("No idea with that number.")
            if x["u"] == me:
                raise ValueError("You cannot report your own idea. Delete it instead.")
            x.setdefault("reports", [])
            first = not x["reports"]
            if me not in x["reports"]:
                x["reports"].append(me)
            x.setdefault("weight", [])
            if (is_owner() or acct_age_days() >= REPORT_MIN_DAYS) and me not in x["weight"]:
                x["weight"].append(me)
            if is_owner() or (len(x["weight"]) >= 3 and not x.get("cleared")):
                x["hidden"] = True
            wjson(DATA / "ideas.json", L)
        if first:
            owner_push("Idea reported", f"#{x['id']} by {x['name']} on {x['t']}: {x['text'][:200]}  (open FILTER to restore or remove)")
        msg, ar = "Thanks, reported. The owner will look at it.", []
    if ar[:1] in (["LIKE"], ["DEL"], ["HIDE"]) and len(ar) > 1 and num(ar[1]):
        iid = int(num(ar[1]))
        with glock("ideas"):
            L = _ideas()
            x = next((y for y in L if y["id"] == iid), None)
            if not x:
                raise ValueError("No idea with that number.")
            if ar[0] == "LIKE":
                if x["u"] == me:
                    raise ValueError("You cannot like your own idea.")
                if me in x["likes"]:
                    x["likes"].remove(me)
                    msg = "Like removed."
                else:
                    x["likes"].append(me)
                    msg = "Liked."
            else:
                if x["u"] != me and not is_owner():
                    raise ValueError("You can only delete your own ideas.")
                L = [y for y in L if y["id"] != iid]
                msg = "Idea removed."
            wjson(DATA / "ideas.json", L)
        ar = []
    bn = banned()
    L = [x for x in _ideas() if not x.get("hidden") and x.get("u") not in bn]
    view = "Latest"
    if ar[:1] == ["TOP"]:
        cut = (dt.datetime.now() - dt.timedelta(days=30)).isoformat()
        sel = sorted([x for x in L if x["ts"] >= cut], key=lambda x: -len(x["likes"]))[:50]
        view = "Most liked, last 30 days"
    elif ar[:1] == ["MINE"]:
        sel = [x for x in reversed(L) if x["u"] == me][:100]
        view = "My ideas"
    elif ar and paper_ok_ticker(ar[0]):
        sel = [x for x in reversed(L) if x["t"] == ar[0]][:100]
        view = f"Ideas on {ar[0]}"
    else:
        sel = list(reversed(L))[:60]
    tick = sorted({x["t"] for x in sel})
    px = {}
    if tick:
        try:
            c = closes(tick, "5d")
            px = {t_: float(c[t_].dropna().iloc[-1]) for t_ in tick if t_ in c.columns and c[t_].dropna().size}
        except Exception as e:
            loop_log("ideas prices", e)
    rows = []
    for x in sel:
        now = px.get(x["t"])
        r_ = (now / x["px"] - 1) * 100 if now and x.get("px") else None
        call = ""
        if r_ is not None and x["v"] != "Watching" and abs(r_) >= 1:
            call = "Right so far" if (r_ > 0) == (x["v"] == "Bullish") else "Wrong so far"
        acts = [f"like ({len(x['likes'])})|IDEAS LIKE {x['id']}"] if x["u"] != me else []
        if x["u"] == me or is_owner():
            acts.append(f"delete|IDEAS DEL {x['id']}")
        if x["u"] != me and me not in x.get("reports", []):
            acts.append(f"report|IDEAS REPORT {x['id']}")
        rows.append({"when": x["ts"][:10], "who": x["name"], "t": x["t"], "v": x["v"], "text": x["text"], "p0": x["px"] or "at the next open", "r": r_, "call": call,
                     "likes": len(x["likes"]), "act": acts[0] if acts else "", "act2": acts[1] if len(acts) > 1 else "", "act3": acts[2] if len(acts) > 2 else "", "_cmd": f"{x['t']} DES"})
    nm = my_name()
    blocks = []
    if nm:
        blocks.append(form("IDEAS POST {ticker} {view} {reason}", [("ticker", "Ticker", ""), ("view", "BULL, BEAR or WATCH", ""), ("reason", "Your reason (20 to 600 characters)", "")],
                           "Post idea", f"Post as {nm}"))
    else:
        blocks.append(name_form("IDEAS", "Pick a public name to post ideas"))
    blocks.append(table(rows, [("when", "Posted", "text"), ("who", "By", "text"), ("t", "Ticker", "cmd"), ("v", "View", "text"), ("text", "Why", "text"), ("p0", "Price then", "num2"),
                               ("r", "Since", "spct1"), ("call", "So far", "text"), ("act", "", "cmdbtn"), ("act2", "", "cmdbtn"), ("act3", "", "cmdbtn")], view)
                  if rows else {"type": "text", "title": view, "text": "No ideas here yet."})
    return {"title": "IDEAS", "sub": "member ideas", "notes": ([msg] if msg else []) + [
        "Members' own ideas, with the price when each was posted and how it has moved since. \"Right so far\" means the stock moved at least 1% the way they called it. "
        "An idea posted while the market is closed starts at the next opening price, and prices from before a stock split are converted. "
        "These are opinions from other members, not advice. Do your own research."],
            "blocks": blocks, "next": ["IDEAS TOP", "IDEAS MINE", "LISTS", "LEARN"], "source": "Prices from Yahoo Finance, may be delayed. Posts are members' opinions."}


# ------------------------------------------------------------------ Word filter for member posts, names and shared list names
import unicodedata as _ud

MILD = {"fuck", "fucking", "fucked", "fucker", "fuckin", "fucks", "shit", "shitty", "shits", "bullshit", "damn", "crap", "piss", "pissed", "ass", "asshole",
        "bastard", "bitch", "bitches", "dick", "wtf", "stfu", "goddamn", "motherfucker", "dumbass", "jackass",
        "shitshow", "shitpost", "shitposting", "shithead", "shitcoin", "shitcoins", "shitstorm", "shitter", "shitting", "shitload", "bullshitting"}
MILD_STEMS = ("fuck",)
THREATS = ["kill yourself", "kill your self", "kill urself", "kill ur self", "kys", "go die", "i will kill you", "ill kill you", "i'll kill you", "shoot you", "doxx", "dox you",
           "hang yourself", "hang your self", "neck yourself"]
# Brand names alone (Venmo, Cash App, Telegram...) are fine to talk about as stocks; only asking people to pay or contact you is blocked.
_PAYS = ("telegram", "whatsapp", "cashapp", "cash app", "venmo", "zelle", "paypal", "signal", "snapchat", "snap")
SCAM = ["dm me", "dm for", "message me", "text me", "signal group", "join my", "join our", "my discord", "free signals", "free signalz", "vip group", "vip signals",
        "guaranteed return", "guaranteed returns", "guaranteed profit", "guaranteed gains", "send me money", "send me", "hit me up", "add me on",
        "dot com", "dot net", "dot io", "dot gg", "dot org", "dot co"] + \
       [f"{p} me" for p in _PAYS] + [f"my {p}" for p in _PAYS] + [f"{p} group" for p in _PAYS] + [f"{p} channel" for p in _PAYS] + [f"on {p} at" for p in _PAYS]
# The worst slurs and hate words, also caught inside longer words in names (NiggerKiller, xXfaggotXx) and across spaces in posts (ni gger).
SEVERE = ["nigger", "nigga", "niggah", "faggot", "fagot", "kike", "tranny", "trannie", "wetback", "raghead", "towelhead", "beaner", "chink", "gook", "spick",
          "coon", "retard", "retards", "whitepower", "heilhitler", "siegheil", "kkk", "rapist", "1488", "jewkiller", "gaskike"]
SEVERE_SUB = ["nigg", "faggot", "fagot", "kike", "tranny", "wetback", "raghead", "towelhead", "whitepower", "whitepride", "heilhitler", "siegheil", "hitler",
              "nazi", "kkk", "rapist", "1488", "jewkill", "gaskike", "beaner", "chink", "gook"]
RESERVED = ["admin", "administrator", "moderator", "mod", "mods", "owner", "staff", "support", "official", "system", "terminal", "quilan", "giggy", "lex",
            "anthropic", "claude", "helpdesk", "team", "security"]
# Look-alike letters from other alphabets that pass for English ones (Cyrillic and Greek)
CONFUSE = str.maketrans({"а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "ɡ": "g", "һ": "h", "ӏ": "l",
                         "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X", "І": "I", "Ј": "J", "Ѕ": "S",
                         "α": "a", "ο": "o", "ν": "v", "ι": "i", "κ": "k", "τ": "t", "ρ": "p", "Α": "A", "Β": "B", "Ε": "E", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M",
                         "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Χ": "X", "Υ": "Y", "Ζ": "Z"})
_ZW = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u2800\u3164\ufe00-\ufe0f\ufeff\uffa0\U000e0000-\U000e0fff]")  # letters nobody sees
LINKS = re.compile(r"https?:/|www\.|discord\.gg|discord(?:app)?\.com/|t\.me/", re.I)
LEET = str.maketrans({"0": "o", "1": "i", "!": "i", "3": "e", "4": "a", "@": "a", "5": "s", "$": "s", "7": "t", "8": "b", "|": "i", "+": "t"})
_WF = {"at": 0, "block": set(), "phr": [], "c1": set()}


def _c1(w):
    return re.sub(r"(.)\1+", r"\1", w)


def _c2(w):
    return re.sub(r"(.)\1{2,}", r"\1\1", w)


def _wf_lists():
    """Built-in list plus the owner's own additions (data/word_filter.json), reloaded every minute."""
    if time.time() - _WF["at"] < 60 and _WF["block"]:
        return _WF
    words = []
    try:
        for ln in (ROOT / "filters" / "blocked_en.txt").read_text(encoding="utf-8").splitlines():
            ln = ln.strip().lower()
            if ln and not ln.startswith("#"):
                words.append(ln)
    except Exception:
        pass
    own = _gread("word_filter.json", {})
    allow = {w.lower() for w in own.get("allow", [])}
    words = [w for w in words if w not in allow] + [w.lower() for w in own.get("block", [])]
    _WF.update(at=time.time(), block={w for w in words if " " not in w}, phr=[w for w in words if " " in w], allow=allow, mild=own.get("mild", "allow"))
    _WF["c1"] = {_c1(w) for w in _WF["block"] if len(w) >= 4}
    return _WF


def _norm(s):
    s = _ud.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return s.translate(LEET)


def _hit(tok, L):
    """'block', 'mild' or ''. Whole words only, with plurals and endings, so 'class' never matches 'ass'."""
    if not tok or tok in L.get("allow", ()):
        return ""
    forms = {tok, _c2(tok)}
    for f in list(forms):
        for suf in ("es", "s", "ing", "ed", "er", "ers", "z"):
            if f.endswith(suf) and len(f) - len(suf) >= 3:
                forms.add(f[: -len(suf)])
    stretched = bool(re.search(r"(.)\1\1", tok))
    if forms & L["block"] or (stretched and _c1(tok) in L["c1"]):
        return "block"
    if forms & MILD or (stretched and _c1(tok) in {_c1(m) for m in MILD if len(m) >= 4}) or any(_c1(f).startswith(MILD_STEMS) for f in forms):
        return "mild"
    return ""


def like_owner(parts, whole):
    """Could this name be taken for the owner or his staff? Quilan_Meehl and TheGiggy can, Quilanna cannot. A capital i passes for a small L."""
    same = lambda x: re.sub(r"[^a-z]", "", x).replace("l", "i")
    return bool(re.search(r"giggy|meehi|(^|the|reai|its|im|iam|mr|officiai)quiian($|s$|officiai|reai|trad|nq|futures|terminai|admin)", same(whole))
                or {same(p) for p in parts} & {"quiian", "quiians", "admin", "admins", "administrator", "moderator", "staff", "officiai", "heipdesk"})


def clean_text(text, kind="post"):
    """Returns (cleaned text, problem). problem is '' when the text is fine (mild swears get starred out)."""
    L = _wf_lists()
    raw = _ZW.sub("", str(text or "")).translate(CONFUSE)
    n = _norm(raw)
    if kind in ("name", "ticker"):
        squash = re.sub(r"[^a-z0-9]", "", n).replace("nazir", "")
        squash_l = re.sub(r"[^a-z]", "", n).replace("nazir", "")
        if any(s in squash or s in squash_l for s in SEVERE_SUB):
            return raw, "That has language that is not allowed here."
        if kind == "name":
            parts = [_norm(p) for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", raw)]
            if is_owner():
                pass
            elif like_owner(parts, squash_l):
                return raw, "That name looks like the site's owner or staff. Pick another one."
            elif squash_l in RESERVED or (parts and _norm(re.sub(r"[\d_]+$", "", raw)).replace("_", "") in RESERVED):
                return raw, "That name is kept for the site's staff. Pick another one."
            for p in parts + [squash_l]:
                if _hit(re.sub(r"[^a-z]", "", p), L) == "block" or re.sub(r"[^a-z]", "", p) in ("rape", "rapes", "raper", "nazi", "nazis"):
                    return raw, "That has language that is not allowed here."
    flat = " " + re.sub(r"[^a-z0-9']+", " ", n).strip() + " "
    if re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", raw, re.I):
        return raw, "Please do not post email addresses."
    if re.search(r"\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}\b", raw):
        return raw, "Please do not post phone numbers."
    if any(f" {p} " in flat for p in THREATS):
        return raw, "Threats and telling people to hurt themselves are not allowed."
    if kind == "post" and any(f" {p} " in flat for p in SCAM):
        return raw, "Promotions, paid groups and asking people to message you are not allowed."
    if any(f" {p} " in flat for p in L["phr"]):
        return raw, "That has language that is not allowed here. Please reword it."
    letters = [c for c in raw if c.isalpha()]
    if kind == "post" and len(letters) >= 25 and sum(c.isupper() for c in letters) / len(letters) > 0.7:
        return raw, "Please do not write in all caps."
    # letters spaced out to dodge the filter: f u c k, f.u.c.k, s-h-i-t
    for m in re.finditer(r"(?:\b[a-z]\b[\s.\-_*]*){3,}", n):
        joined = re.sub(r"[^a-z]", "", m.group(0))
        if joined in THREATS:
            return raw, "Threats and telling people to hurt themselves are not allowed."
        if _hit(joined, L) or joined in SEVERE:
            return raw, "That has language that is not allowed here. Please reword it."
    # a slur split across two or three pieces: "ni gger", "n-i-gger"
    toks = re.findall(r"[a-z]+", re.sub(r"[^a-z ]", " ", re.sub(r"(?<=[a-z])[.\-_*](?=[a-z])", "", n)))
    for i in range(len(toks)):
        for k in (2, 3):
            if i + k <= len(toks) and "".join(toks[i:i + k]) in SEVERE and min(len(x) for x in toks[i:i + k]) <= 4:
                return raw, "That has language that is not allowed here. Please reword it."
    for tok in toks:
        if tok in SEVERE or _c2(tok) in SEVERE or re.sub(r"(es|s)$", "", tok) in SEVERE:
            return raw, "That has language that is not allowed here. Please reword it."
    if kind == "post" and any(re.search(r"[A-Za-z]", w) and any(c.isalpha() and not _ud.name(c, "LATIN").startswith("LATIN") for c in w) for w in re.findall(r"\w+", raw)):
        return raw, "Please use plain letters. Mixing in letters from other alphabets is not allowed."
    out, bad = [], False
    pos = 0
    for m in re.finditer(r"[A-Za-z0-9@$!|+]+", raw):
        tok = _norm(m.group(0))
        tok = re.sub(r"[^a-z]", "", tok)
        h = _hit(tok, L)
        if h == "block":
            bad = True
            break
        out.append(raw[pos:m.start()])
        out.append(m.group(0)[0] + "*" * (len(m.group(0)) - 1) if h == "mild" and L.get("mild") == "star" else m.group(0))
        pos = m.end()
    if bad:
        return raw, "That has language that is not allowed here. Please reword it."
    out.append(raw[pos:])
    cleaned = "".join(out)
    if kind == "name" and cleaned != raw:
        return raw, "Pick a name without swear words."
    return cleaned, ""


@fn("filter", "Owner only: word filter and reported posts", "FILTER · FILTER ADD word · FILTER ALLOW word · FILTER DEL word · FILTER TEST some text · FILTER RESTORE 12 · FILTER BAN name",
    ticker=False, group="Community", hidden=True)
def filter_page(t="", a="", raw="", **kw):
    if not is_owner():
        raise ValueError("Only the site owner can open this page.")
    ar = args(a)
    msg = ""
    if ar[:1] in (["ADD"], ["ALLOW"], ["DEL"]) and len(ar) > 1:
        w = " ".join(str(raw or "").split()[1:]).lower().strip() or " ".join(ar[1:]).lower()
        w = w[:40]
        with glock("word_filter"):
            own = _gread("word_filter.json", {"block": [], "allow": []})
            own.setdefault("block", []), own.setdefault("allow", [])
            for k_ in ("block", "allow"):
                own[k_] = [x for x in own[k_] if x != w]
            if ar[0] == "ADD":
                own["block"].append(w)
                msg = f"Now blocking: {w}"
            elif ar[0] == "ALLOW":
                own["allow"].append(w)
                msg = f"Now allowing: {w}"
            else:
                msg = f"Removed your rule for: {w}"
            wjson(DATA / "word_filter.json", own)
        _WF["at"] = 0
    if ar[:2] in (["MILD", "STAR"], ["MILD", "ALLOW"]):
        with glock("word_filter"):
            own = _gread("word_filter.json", {"block": [], "allow": []})
            own["mild"] = ar[1].lower()
            wjson(DATA / "word_filter.json", own)
        _WF["at"] = 0
        msg = "Mild swearing is now starred out." if ar[1] == "STAR" else "Mild swearing is now shown as written."
    if ar[:1] == ["TEST"]:
        txt = " ".join(str(raw or "").split()[1:])
        cleaned, prob = clean_text(txt)
        msg = f"Blocked: {prob}" if prob else (f"Allowed, shown as: {cleaned}" if cleaned != txt else "Allowed as written.")
    if ar[:1] in (["RESTORE"], ["REMOVE"]) and len(ar) > 1 and num(ar[1]):
        iid = int(num(ar[1]))
        with glock("ideas"):
            L = _ideas()
            if ar[0] == "RESTORE":
                for x in L:
                    if x["id"] == iid:
                        x["hidden"], x["reports"], x["weight"], x["cleared"] = False, [], [], True
                msg = "Post restored. Reports can no longer hide it."
            else:
                L = [x for x in L if x["id"] != iid]
                msg = "Post removed."
            wjson(DATA / "ideas.json", L)
    if ar[:1] in (["BAN"], ["UNBAN"]) and len(ar) > 1:
        who = str(raw or "").split()[1] if len(str(raw or "").split()) > 1 else ar[1]
        with glock("banned"):
            bn = banned()
            if ar[0] == "BAN":
                u_ = next((v for n_, v in paper_names().items() if n_.lower() == who.lower()), None)
                if not u_:
                    raise ValueError(f"No member with the public name {who}.")
                if u_ == (uid() or "local"):
                    raise ValueError("You cannot ban yourself.")
                bn[u_] = who
                with glock("shared_lists"):
                    wjson(DATA / "shared_lists.json", {k_: v for k_, v in _lists().items() if v.get("owner") != u_})
                msg = f"Banned {who}: their posts are hidden, their lists unshared, and they cannot post, like, report or share. Their name stays taken."
            else:
                u_ = next((k_ for k_, v in bn.items() if v.lower() == who.lower()), None)
                if not u_:
                    raise ValueError(f"{who} is not banned.")
                bn.pop(u_)
                msg = f"Unbanned {who}."
            wjson(DATA / "banned.json", bn)
    own = _gread("word_filter.json", {"block": [], "allow": []})
    mild_on = own.get("mild", "allow") == "star"
    rep = [x for x in reversed(_ideas()) if x.get("reports")]
    rows = [{"id": x["id"], "who": x["name"], "t": x["t"], "text": x["text"], "n": len(x["reports"]), "st": "Hidden" if x.get("hidden") else "Visible",
             "a1": f"restore|FILTER RESTORE {x['id']}", "a2": f"remove|FILTER REMOVE {x['id']}"} for x in rep[:100]]
    blocks = [table(rows, [("id", "#", "num0"), ("who", "By", "text"), ("t", "Ticker", "text"), ("text", "Post", "text"), ("n", "Reports", "num0"), ("st", "Status", "text"),
                           ("a1", "", "cmdbtn"), ("a2", "", "cmdbtn")], "Reported posts") if rows else {"type": "text", "title": "Reported posts", "text": "Nothing reported."},
              form("FILTER TEST {text}", [("text", "Try a sentence", "")], "Test", "Test the filter"),
              form("FILTER BAN {name}", [("name", "Public name to ban", "")], "Ban", "Ban a member"),
              table([{"n": v, "b": f"unban|FILTER UNBAN {v}"} for v in banned().values()], [("n", "Banned", "text"), ("b", "", "cmdbtn")], "Banned members")
              if banned() else {"type": "text", "title": "Banned members", "text": "Nobody is banned."},
              form("FILTER ADD {word}", [("word", "Word or phrase to block", "")], "Block it", "Your own rules"),
              form("FILTER ALLOW {word}", [("word", "Word the filter wrongly blocks", "")], "Allow it", ""),
              table([{"x": "Mild swearing (fuck, shit and the like): " + ("starred out" if mild_on else "shown as written"),
                      "b": "show as written|FILTER MILD ALLOW" if mild_on else "star it out|FILTER MILD STAR"}], [("x", "", "text"), ("b", "", "cmdbtn")]),
              {"type": "text", "title": "Your rules", "text": ("Blocking: " + (", ".join(own.get("block", [])) or "none") + "\nAllowing: " + (", ".join(own.get("allow", [])) or "none"))}]
    return {"title": "FILTER", "sub": "word filter (owner)", "notes": ([msg] if msg else []) + [
        "Posts with slurs, sexual content, threats, contact details or promotions are refused with a short reason. Mild swearing is allowed unless you switch on stars below. "
        f"You get a phone push (RT_ALERT_TOPIC) on a post's first report. Three reports from accounts at least {REPORT_MIN_DAYS} days old hide a post until you restore or remove it here; "
        "a post you restore cannot be hidden by reports again. Your own report hides a post at once."],
            "blocks": blocks, "next": ["IDEAS"], "source": "Built-in list based on LDNOOBW (CC BY 4.0), changed for this terminal, plus your own rules."}


# ------------------------------------------------------------------ WHATSNEW: release notes shown once after an update
CHANGELOG = [
    ["0.23.0", "2026-12-28", [("Up or down", "Before the bell, pick whether SPY, QQQ and NVDA close higher or lower than the day before. Right picks build a streak, one wrong pick starts it over. Nobody sees what you picked, and your streak is only on the list if you put it there.", "UPDOWN"),
                              ("Play a trade back", "Open a closed trade in your journal and watch it again, candle by candle. Then make a card of it to save or post. The dollars stay off the card unless you switch them on.", "JOURNAL TRADES")]],
    ["0.22.2", "2026-12-24", [("New indicator: Move lines", "Open a chart, tap Indicators and add Move lines. It shows where the move began, the price at which it is over, and the chance to reach the next prices before that. The same count as on the page How far it goes. It says how far, not which way.", "SPY GP 6M MOVE")]],
    ["0.22.1", "2026-12-23", [("Fixed: the More menu on iPhones", "Home at the top of the menu sat under the clock and could not be tapped. With a group open, Settings and Sign out hid behind the bar at the bottom."),
        ("Calmer background", "The light that followed the mouse or your finger is gone.")]],
    ["0.22.0", "2026-12-23", [("Alerts straight to your phone", "No other app needed. Open Alerts and turn them on once: price levels, new filings and the morning digest then come to your phone or computer, also when the site is closed. On an iPhone, put the site on your Home Screen first, the page shows how.", "ALRT"),
                              ("Weekly moves", "How far options think 40 of the most traded stocks and funds can go until Friday, next to how far they usually go in that time.", "WEEK"),
                              ("One option in plain words", "Tap a price in any option chain. You see what it costs, what the stock has to do, the chance, and what the option is worth at every price on the way.", "NVDA OPTION"),
                              ("Day habits", "How days really go: does the gap close, when the high and the low are made, what the first hour says. Counted in years of prices, next to what pure chance would do.", "SPY HABITS"),
                              ("How far it goes", "From the last turn, how far such a move usually runs, and how rare it is when it goes further.", "SPY REACH"),
                              ("Practice with the money you really have", "Start your paper account with any amount from $100 up, and buy for $20 or $50 instead of whole shares.", "PAPER"),
                              ("Charts for day traders", "On 1D and 5D you pick how long one candle is, from 1 minute to 1 hour, and stocks can show the hours before the open and after the close.", "NVDA GP"),
                              ("Funds explained", "Open any ETF: what is in it, what it costs you a year in dollars, and what it gained.", "SPY DES"),
                              ("Options for futures", "NQ, ES and RTY now show gamma levels, the chain and the rest, taken from the options on their index and moved to fit the future.", "NQ=F GEX"),
                              ("Fixed, after checking every page", "Yields and price ratios of foreign companies, expected moves, position size for futures, dividend streaks, times that were an hour or more off, and many words that were hard to understand. When a source does not answer, the site now says so and shows how old a price is.")]],
    ["0.21.3", "2026-12-23", [("Fixed: today's move", "The move next to a stock's price was measured from the last trade after hours. Now it is measured from yesterday's close, the way everybody else does it. On most days the difference was small, after earnings it could be big."),
                              ("Safer links", "A link to this site only ever opens a page. It cannot change your settings, your paper account or your lists, no matter how it is written. A watchlist you shared stops being shared for everyone the moment you give up your public name or delete it."),
                              ("Fixed on the phone", "After a short message had shown up, a spot near the bottom of the screen did not react to taps any more.")]],
    ["0.21.2", "2026-12-23", [("Journal: write down any trade yourself", "New trade in the Journal takes a trade from anywhere: a stock, an option, a future or a coin. An option has boxes for call or put, strike and expiration, or type it in one go, like SPY 600c 1/15. A spread can have up to four legs with one price. It adds up while you type, and next to it you write why you took it, which strategy it was, whether it was your plan or your own call, how you felt, how far it went against you and what you learned. All of it stays with you. A typo can be put right later.", "JOURNAL NEW"),
                              ("It shows you what your feelings cost", "The journal overview now adds up your trades by how you felt and by plan, own call or impulse, and says how far down your winners usually were before they worked.", "JOURNAL"),
                              ("More ways to bring in trades", "Excel files, saved MetaTrader reports, and rows you copy from a web page or your own spreadsheet, also with call or put, strike and expiration in columns of their own. Schwab, Fidelity, E*TRADE, Interactive Brokers, tastytrade and MetaTrader now have their steps on the page too.", "JOURNAL IMPORT"),
                              ("Desk: make it fit you", "On a computer, drag the edge between two panels to make them wider, narrower, taller or shorter. Point at a panel to fold it away or let it fill the desk. Every desk remembers its own sizes."),
                              ("Fixed", "In an empty journal, Add one by hand led nowhere. All time on the journal overview showed only this month, and the account you picked was forgotten on the next page. Charts of low-priced stocks no longer show prices below zero on the scale.")]],
    ["0.21.0", "2026-12-22", [("Your paper account is private now", "Nobody else sees your practice account unless you say so, also if you were on the leaderboard before. To be on it, open Paper account, tap Who can see it and pick what others may see: only your return, or your return and your stocks. You can take it back at any time. Your portfolio, alerts, notes and the watchlists you have not shared are for you alone, as they always were.", "PAPER"),
                              ("A trade journal of your own", "Bring in the file from your broker (Tradovate, TopstepX, NinjaTrader, TradingView, Robinhood, Webull, thinkorswim, or any list of buys and sells). It pairs your buys and sells, options and spreads included, checks every trade against the rules you set for yourself, and shows what makes you money and what costs you money. Only you can see it, and you can delete all of it at any time. It is new, so if your file is not read right, tell us under Send feedback.", "JOURNAL"),
                              ("Game plan: the prices that matter", "Open any stock, index, future or coin and pick Plan. One ladder with the highs and lows, averages and option levels around the price, for today or for the week, plus how far it usually moves and what news is due.", "SPY PLAN"),
                              ("Before the bell", "The morning on one page: futures, your stocks, what is moving before the open and why, who reports, what news is due and which stocks are halted.", "PREP"),
                              ("What happened next", "Pick a setup, like a gap up or a 52-week high, and see how often stocks were higher afterwards. An ordinary day stands right next to it, so you can see whether the setup means anything.", "SETUP"),
                              ("Two new desks", "On a computer, Desk now has a Day and a Week screen, ready to use. If you built desks of your own before, you find the two under New desk."),
                              ("Fixed", "Market breadth, Unusual volume and Short squeeze left out Apple, NVIDIA and other very big companies. They are counted now. One slow answer from a data source no longer holds up a whole page.")]],
    ["0.20.0", "2026-12-22", [("Pages open faster", "Most pages now show their last numbers at once and swap in the new ones a moment later, also for the first person of the day. When you open a stock, its other tabs get ready while you read. The slowest pages (Portfolio, Stock screener and Peers) no longer make you wait."),
                              ("A new calendar", "A real month view. Click a day to see what is due in plain words, with the last reading and the time where you live. On a phone it is a strip of days and one short list. Market holidays, early closes and options expiration days are on it too.", "CAL"),
                              ("Prediction odds: three times as many on a screen", "Small live cards from Polymarket, three in a row on a computer. Show charts opens the big ones.", "ODDS"),
                              ("The whole market map in one window", "It opens right away and keeps up with prices while you watch. Click a sector to zoom in.", "MAP"),
                              ("Fixed", "The price line on a stock's Summary was boxy on short ranges, it is a straight line between prices again. Inflation over a year now compares with the right month: October 2025 was never published, and that shifted a year of the chart.")]],
    ["0.19.1", "2026-12-22", [("A new layout on computers", "Your watchlist stays on the left with live prices. A stock shows its price, chart, news and key numbers on one screen, and everything else sits in the menu on the far left. Fold the menu or the list when you want more room. Prefer the old one? Pick Classic in the Layout menu at the top right."),
                               ("Desk: build your own screen", "On a computer, open Desk to put a chart, your watchlist, news, options levels or any other page side by side. Drag a panel by its title to move it, and make as many desks as you like."),
                               ("A new look, on phones too", "Clear glass over slowly moving light that turns a little green or red with the market. Highlights slide to where you tap, and you can drag a finger along the bottom bar on a phone. More colors are in Settings.", "SETTINGS"),
                               ("Prices keep moving while you look", "A stock you have open on a phone now updates about once a minute. Leave Home or a desk open on a computer and its map, charts, news and paper account stay up to date too."),
                               ("Easier to read on a phone", "Labels under charts are short and no longer cut off, a move of zero has no plus or minus, and a stock shows the same price everywhere on the page.")]],
    ["0.18.12", "2026-12-21", [("Much faster, on every device", "The site opens right away with the last prices it had, then swaps in new ones a moment later. While it does, those numbers are slightly dimmed or the page says Updating. Tapping a stock shows its price at once, changing the chart range is instant on a phone, and pages use a lot less data on a weak signal."),
                                ("Holds up when a source is down", "If a data source stops answering, pages now fall back to the last good numbers (marked Delayed) instead of making everyone wait. Paper orders are never filled on an old price.")]],
    ["0.18.11", "2026-12-21", [("Pages open at the top again on computers", "After visiting Home on a computer, every page you opened landed underneath the greeting and the market map. Now the page replaces Home, like it should.")]],
    ["0.18.10", "2026-12-21", [("Bug fixes", "The Discord link page opens. Changing Look or Menu on a phone keeps the new layout, and turning the phone no longer breaks it. The Phone layout setting no longer empties itself. Paper orders placed after hours show as successful. You can pick a public name while posting an idea, deleting an idea asks first, and long row names wrap.")]],
    ["0.18.9", "2026-12-21", [("Discord commands", "In servers with Giggy's Terminal bot: /leaderboard, /rank (a trader's rank and return), /ideas (the most-liked ideas on a stock) and /link (ties your Discord to your account so /rank shows you).", "LINK")]],
    ["0.18.8", "2026-12-21", [("Readable dropdowns", "Dropdown lists (like the Look picker) showed light text on a white list on some computers. They now use the site's own dark colors.", "")]],
    ["0.18.7", "2026-12-21", [("Daily Discord update", "The Discord feed is now one post each trading day after the close: the top of the paper leaderboard and the ideas members liked most. An idea needs at least 3 likes to be shared.", "")]],
    ["0.18.6", "2026-12-21", [("The new phone layout is now standard", "On a phone you now get the new layout by default: tabs along the bottom, your watchlist on Home, and stocks that slide up as a sheet. Prefer the old one? Open Settings and set Phone layout to Classic. Computer layout is unchanged.", "SETTINGS")]],
    ["0.18.5", "2026-12-21", [("Cleaner lists on your phone", "In the new phone layout, tables like Peers, Earnings, Estimates, Seasonality, Insiders and Holders are now simple rows: the name on the left, the number that matters and a green or red pill on the right. Tap a row for the rest. On a stock, More now opens a sheet of pages instead of stretching the tab row.", "")]],
    ["0.18.4", "2026-12-21", [("Put your watchlist in your order", "In the new phone layout, tap Edit above your watchlist, then hold the grip on the right of a row and slide it up or down. The order is saved to your account and the price strip follows it.", "")]],
    ["0.18.3", "2026-12-21", [("Green and red where it counts", "In the new phone layout, the day's change on every row is now a green or red pill, so you can read your watchlist and positions at a glance.", "")]],
    ["0.18.2", "2026-12-21", [("New phone layout fixes", "In the new phone layout: the bottom tabs now respond to taps (they were dead), every page for a stock or index (options, gamma, flow, estimates, filings and the rest) is one tap away at the bottom of its sheet, and the full chart is a clean full-screen view with one bar for the time range, indicators, chart type and a tools menu, plus a button to get back out.", "")]],
    ["0.18.1", "2026-12-21", [("New phone layout: Trade and Community", "With the new phone layout turned on in Settings: the Trade tab shows your account value, rank, cash, positions, orders and history, with a + button for a quick practice trade. Community is a feed of member ideas with how each call has done, a leaderboard, and a + button to post. Add or remove watchlist stocks right from Home.", "SETTINGS")]],
    ["0.18.0", "2026-12-21", [("New phone layout (beta)", "On a phone, open Settings and turn on \"New phone layout (beta)\". Tap any stock and it slides up as a sheet: big price, a clean chart you can press and slide on, key numbers, your scorecard, your paper position, what members think, and one-tap paper Buy and Sell. Home shows your watchlist as simple rows, and a new Markets tab has index cards, sector moves and prediction odds. Computer layout is unchanged.", "SETTINGS")]],
    ["0.17.20", "2026-12-21", [("Phone clean-up", "On a phone, financial statements now show the numbers next to each line (long labels wrap instead of pushing the numbers off screen). Title bars stay on one line, chart indicator chips scroll sideways in one row, the pop-up explanations close when you scroll, and Settings and lesson buttons no longer run off the edge.", "AAPL FA")]],
    ["0.17.19", "2026-12-20", [("Market map loads faster", "The map is now prepared once for everyone and served instantly. While it is still being built after an update, the home page says how far along it is instead of showing an empty box.", "MAP")]],
    ["0.17.18", "2026-12-20", [("Menu remembers what you closed", "Opening \"more\" or pinning a page no longer pops other menu groups (like Markets) back open.", "")]],
    ["0.17.17", "2026-12-20", [("Smoother menu", "The extra pages in each menu group now open from a quiet \"5 more\" line, show under a thin divider, and close with \"Show less\" at the bottom.", "")]],
    ["0.17.16", "2026-12-20", [("A tidier menu you can pin", "The menu now has five groups: Markets, Research, Macro, Community and Portfolio. Each shows the everyday pages first, with the rest under More. Tap the star next to any page to pin it to the top (up to 6). Help is at the bottom of the menu.", "")]],
    ["0.17.15", "2026-12-20", [("Market map", "A new Market map page shows every stock as a box: bigger box, bigger company; green is up, red is down. Switch between the S&P 500, the Nasdaq 100 and your own stocks (watchlists and paper trades). Tap a sector to zoom in, tap a stock to open it. On a computer, the home page shows the S&P 500 map too.", "MAP")]],
    ["0.17.14", "2026-12-20", [("Clearer page labels after hours", "On a stock page outside regular hours, the label in the title bar now shows the session pill (like the moon for Overnight) and says the price is the last close, instead of \"updated 0s ago\".", "")]],
    ["0.17.13", "2026-12-20", [("Market session at a glance", "A small pill shows whether US stocks are in Market open, Pre-market, After hours, Overnight or Market closed. On a stock, outside regular hours you also see the last close time, the after-hours or pre-market price, and how Nasdaq futures are moving right now.", "AAPL DES")]],
    ["0.17.12", "2026-12-20", [("A home page that changes every day", "Home now opens with how the market is doing today, your paper account and leaderboard rank, your next lesson with your streak, and the top member idea this week. Tap any card to jump in.", "HOME"),
                               ("Smoother and calmer", "Buttons press and spring back, the highlight slides between tabs, prices flash green or red when they change, and pages show a soft outline while they load instead of a blank box. If your device has Reduce Motion on, all of it turns off.", "")]],
    ["0.17.11", "2026-12-20", [("Chart indicators you pick", "Tap Indicators on any chart to stack moving averages (any length), Bollinger, VWAP, volume, ATR, OBV, RSI, MACD, Stochastic and earnings dates. Each oscillator gets its own strip, and your picks are remembered. On a computer you can now hold and drag the chart in any direction.", "SPY GP 6M"),
                               ("Deeper lessons", "Every lesson has a worked example and a find-it task that sends you around the terminal for a real number, checked against the live figure. A Next lesson button keeps you moving, and there is a new Reading a chart path.", "LEARN")]],
    ["0.17.10", "2026-12-19", [("New phone home", "On phones, Home now opens with big tiles for what most people come for: look up a stock, practice trading, lessons and member ideas. New members also get a Start here checklist that ticks off as they go.", "LEARN"),
                               ("Honest Live label", "Live now means the price itself is fresh: stocks only while the market is really open (holidays counted), futures marked Delayed 10 to 15 min, crypto live around the clock. Charts and quotes refresh every minute while the market is open (Settings to turn off), and a chart you have zoomed is left alone.", "NQ=F GP 1D"),
                               ("Short phone guide", "Help on a phone is now a short guide written for the phone layout.", "HELP")]],
    ["0.17.9", "2026-12-19", [("Discord posts", "The terminal can now post the weekly paper trading leaderboard (Fridays after the close) and member ideas the community likes into a Discord channel.", "LEADERS")]],
    ["0.17.8", "2026-12-19", [("Fairer leaderboard", "Paper accounts now follow stock splits, orders placed while the market is closed fill at the next day's opening price, and the board ranks accounts at least 7 days old that have traded 3 different stocks. Resets are shown.", "LEADERS"),
                              ("Safer community", "Names, shared lists and posts get a stronger filter. Talking about Venmo, Cash App or Telegram as companies is fine now; asking people to pay or message you still is not.", "IDEAS"),
                              ("Phone fixes", "Scorecard and lesson quizzes read properly on phones, index cards show names like S&P 500, the tour fits the phone layout, and a stretched chart can be dragged up and down. Reset or double tap fits it again.", "LEARN"),
                              ("Foreign company valuations", "DCF now converts cash flow for companies that report in other currencies (TSM, BABA, ASML) and explains why banks need a different method.", "TSM DCF")]],
    ["0.17.7", "2026-12-19", [("Phone charts: pinch and stretch", "Pinch-to-zoom on phone charts now stays zoomed instead of snapping back, and you can drag the price axis up or down with one finger to stretch or squeeze the prices, like TradingView. Double tap still resets.", "SPY GP")]],
    ["0.17.3", "2026-12-19", [("New phone layout", "On phones: a bottom bar (Home, Markets, Search, Trade, More), a one-row header, and wide tables shown as easy-to-read cards. The calendar is grouped by day and ideas read like posts. Computers look the same.", "MKT")]],
    ["0.17.2", "2026-12-19", [("Settings fix", "On phones you could get stuck in Settings. It now has Done buttons, and tapping the gear again takes you back. Clearing your portfolio or watchlist from Settings now asks first.", "SETTINGS")]],
    ["0.17.1", "2026-12-19", [("Cleaner community", "Ideas, names and shared lists now block slurs, sexual content, threats, contact details and promotions. "
                                                    "Use Report on any idea that crosses the line.", "IDEAS")]],
    ["0.17.0", "2026-12-21", [("Paper trading", "Practice with $100,000 of pretend money: buy and sell US stocks and ETFs, use limit orders, and track your return.", "PAPER"),
                              ("Leaderboard", "Pick a name and see how you rank against everyone else on the terminal.", "LEADERS"),
                              ("Learning paths", "16 short lessons in 4 paths, from what a stock is to sizing a trade. Each ends with a page to try and a quick question.", "LEARN"),
                              ("Ideas", "Post a stock idea with your reason. Everyone sees the price when you posted and how it has done since.", "IDEAS"),
                              ("Shared watchlists", "Share your watchlist with the community, or copy someone else's.", "LISTS"),
                              ("New sidebar", "The menu moved to a slim sidebar that opens when you point at it. Pin it open, or switch back to the top menu in Settings. On phones, tap the menu button.", "SETTINGS"),
                              ("Liquid glass by default", "New visitors start in the Liquid glass look. You can still change it at the top.", "SETTINGS")]],
    ["0.16.1", "2026-12-19", [("Stock splits handled", "PORT now has an Avg cost column and an optional date bought. With a date, splits since then convert your shares and cost automatically; without one, recent splits are flagged.", "PORT"),
                              ("Fairer DCF", "DCF uses an adjusted beta like Bloomberg's default, says when it capped your growth, and tells you what growth today's price assumes.", "NVDA DCF"),
                              ("Scorecard P/E on real profits", "SCORE judges price on the last 12 months' profit and shows the forward P/E beside it. DES shows both.", "NVDA SCORE"),
                              ("Clearer report card", "PORT's report card now shows your real return since buying first, and says plainly that the other numbers test today's mix over the past year.", "PORT"),
                              ("Fixes", "Energy inventories now come straight from the EIA, 10-K changes works for more companies (like TSLA), Dragoneer loads, and BRK-B style tickers match.", "ENERGY")]],
    ["0.16.0", "2026-12-19", [("Big funds (13F)", "See what about 50 famous investors own, from Buffett to Burry, and what they bought and sold last quarter.", "FUNDS"),
                              ("Company scorecard", "Five plain checks on any stock: growth, profit, debt, cash and price.", "AAPL SCORE"),
                              ("Dividends", "A dividend calendar plus a safety check on any dividend stock.", "KO DIV"),
                              ("ETF look-through", "What's inside a fund, and how much two funds overlap.", "QQQ ETF VGT"),
                              ("10-K changes", "New and removed risk warnings in a company's annual report vs last year.", "AAPL DIFF"),
                              ("IPO calendar", "New IPO filings, recent IPOs and when insiders can first sell.", "IPO"),
                              ("Macro: debt, currencies, energy", "The national debt and its interest cost, the dollar vs the world, and oil inventories.", "TSY")]],
    ["0.13.0", "2026-12-19", [("Jump to any page", "Press Ctrl+K (Cmd+K on a Mac) and type what you want: chart, insiders, calendar. Also under Help.", "PAGES"),
                              ("Portfolio report card", "A new tab on your portfolio: you vs the S&P 500, return for the risk, worst drop, and whether one stock dominates.", "PORT"),
                              ("Market breadth", "How many stocks are really rising. Shows if a rally is broad or just a few giants.", "BREADTH"),
                              ("Unusual volume", "Stocks trading far more shares than normal today.", "UVOL"),
                              ("Short squeeze watch", "Heavy failed trades plus rising price and volume, from SEC data.", "SQZ"),
                              ("Earnings for everyone", "The calendar now shows the biggest companies' earnings, plus your own stocks.", "CAL")]],
    ["0.12.5", "2026-12-19", [("Stock screener works again", "The screener page was showing an error. It is fixed, saved screens included.", "SCREEN"),
                              ("Safer shared links", "Links people share only open pages now. A link can never change your portfolio, watchlist, notes or alerts.", ""),
                              ("Easier chart zoom", "On a computer, scroll to zoom and drag to move around on every chart, like TradingView. Double-click to reset.", "NVDA GEX"),
                              ("Earnings times on the calendar", "Earnings rows now say before the open or after the close.", "CAL"),
                              ("Liquid glass fixes for phones", "Menus open properly on iPhone, and chart popups are readable.", "")]],
    ["0.12.3", "2026-12-19", [("Calendar impact levels", "Every event is tagged High, Medium or Low impact with its time, like ForexFactory. Try the High impact + your earnings filter.", "CAL"),
                              ("Explanations everywhere", "Tap or hover any line on the financial statements to see what it means.", "AAPL FA"),
                              ("Smoother Liquid glass", "The glass look is much lighter on your graphics now, and phones skip the blur.", "")]],
    ["0.12.0", "2026-12-19", [("Economic calendar", "CPI, jobs, GDP, PCE and other big reports are now on the Calendar, with the market movers marked.", "CAL"),
                             ("News wire", "Press releases straight from the Fed, SEC, the economic data office and the CFTC, newest first.", "WIRE"),
                             ("Insider buying", "Every recent open-market purchase by company insiders across the whole market, plus cluster buys and CEO buys.", "IBUY"),
                             ("Following", "Posts from The Kobeissi Letter, Unusual Whales, Watcher Guru and BRICS News in one place. Add your own accounts.", "FOLLOW")]],
    ["0.11.0", "2026-12-19", [("Smoother charts", "Price charts now zoom and move like TradingView: scroll or pinch to zoom, drag or swipe to move, double-click or double-tap to reset.", "AAPL GP"),
                              ("Faster Liquid glass", "The glow that followed your mouse is gone, so the Liquid glass look no longer slows down.", "")]],
    ["0.10.0", "2026-12-18", [("Settings", "Your look, start page, default chart add-on, phone alerts, digest, account and data, all in one place. Top right, the gear.", "SETTINGS"),
                              ("Live or delayed", "Every page now shows how fresh its data is, and says so plainly when a source is slow.", ""),
                              ("Forgot password", "Reset by email (save one in Settings) or with your recovery code.", "")]],
    ["0.9.0", "2026-12-18", [("Morning digest", "One push on weekday mornings: futures, your movers, earnings today, the Fed and new filings. Turn it on in Alerts.", "ALRT"),
                             ("Several watchlists", "Keep up to 10 lists and switch between them. The one you pick runs in the top strip.", "WL"),
                             ("Saved screens", "Name a custom screen and it stays as a tab on the screener.", "SCREEN CUSTOM"),
                             ("Chart add-ons", "Bollinger bands, VWAP, MACD and earnings markers, in the new Add row under any chart.", "AAPL GP 6M MACD"),
                             ("Compare on the chart", "Put a second ticker on the same chart, scaled to the same start.", "AAPL GP 1Y VS QQQ"),
                             ("Sector rotation", "Which sectors lead or lag the S&P 500, and which are turning up.", "ROT")]],
    ["0.8.0", "2026-12-17", [("Earnings page", "Past earnings-day moves and the move options are pricing for the next report.", "AAPL ERN"),
                             ("Volatility page", "What options imply against how much the stock really moves, plus skew.", "AAPL VOL"),
                             ("Seasonality", "Which months and weekdays have been good or bad.", "QQQ SEAS"),
                             ("Correlation", "See which of your holdings are really the same bet.", "CORR"),
                             ("Position size calculator", "Contracts or shares for the dollars you want to risk.", "RISK MNQ 25 200"),
                             ("Share and CSV", "Share a link to any page, and download any table as a spreadsheet file.", "")]],
    ["0.7.0", "2026-12-17", [("Gamma exposure", "Call wall, put wall and the gamma flip level.", "SPY GEX"), ("Options flow", "Unusual options activity and short-sale volume.", "AAPL FLOW"),
                             ("Calendar", "Earnings for your stocks, Fed decisions and Treasury auctions.", "CAL"), ("New looks", "Liquid glass and Aurora, in the Look menu at the top right.", "")]],
    ["0.6.0", "2026-12-17", [("DCF fair value", "Put in your own WACC and growth and get a value per share.", "META DCF"), ("Stock screener", "Filter every US-listed company on growth, margins and cash.", "SCREEN"),
                             ("Search filings", "Find any word or phrase inside SEC filings.", "SRCH going concern"), ("Filing alerts", "A phone push when a company you follow files with the SEC.", "ALRT")]],
    ["0.5.0", "2026-12-17", [("Fed rate path", "What futures are pricing for the Fed, month by month.", "FED"), ("Prediction odds", "Live Polymarket odds on the Fed and the economy.", "ODDS"),
                             ("Futures positioning", "Who is long and short NQ, ES, gold, oil and more.", "COT"), ("Treasury auctions", "Upcoming auctions and how the last ones went.", "AUC")]]]


@fn("whatsnew", "What's new: the latest features", "WHATSNEW", ticker=False, group="Help")
def whatsnew(t="", a="", **kw):
    rel = [{"v": v, "date": d_, "items": [{"title": i[0], "text": i[1], "cmd": i[2] if len(i) > 2 else ""} for i in items]} for v, d_, items in CHANGELOG]
    blocks = []
    for r in rel:
        rows = [{"what": i["title"], "text": i["text"], "go": f"try it|{i['cmd']}" if i["cmd"] else ""} for i in r["items"]]
        blocks.append(table(rows, [("what", "New", "text"), ("text", "What it does", "text"), ("go", "", "cmdbtn")], title=f"Version {r['v']}  ·  {r['date']}"))
    return {"title": "WHATSNEW", "sub": "what's new", "releases": rel, "version": app_version(), "blocks": blocks, "source": ""}


# ------------------------------------------------------------------ usage counts and error log (for whoever runs the site)
def track(name, err=None):
    try:
        st = S.__dict__.setdefault("USAGE", {"n": 0, "days": {}})
        day = st["days"].setdefault(dt.date.today().isoformat(), {"calls": {}, "users": []})
        day["calls"][name] = day["calls"].get(name, 0) + 1
        u = uid()
        if u and u not in day["users"]:
            day["users"].append(u)
        st["n"] += 1
        f = DATA / "usage.json"
        if st["n"] % 25 == 0:
            old = own_read(f, {})
            for d_, v in st["days"].items():
                o = old.setdefault(d_, {"calls": {}, "users": []})
                for k_, c_ in v["calls"].items():
                    o["calls"][k_] = o["calls"].get(k_, 0) + c_
                o["users"] = sorted(set(o["users"]) | set(v["users"]))
            for d_ in sorted(old)[:-60]:
                old.pop(d_)
            wjson(f, old)
            st["days"] = {}
        if err is not None and not isinstance(err, (ValueError, RuntimeError)):
            lf = ROOT / "logs" / "errors.log"
            lf.parent.mkdir(exist_ok=True)
            log_room(lf)
            with lf.open("a", encoding="utf-8") as fh:
                fh.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {name}: {type(err).__name__}: {no_keys(err)[:300]}\n")
            topic = os.environ.get("RT_ALERT_TOPIC", "").strip()
            if topic and time.time() - S.CACHE.get(("erralert",), (0, 0))[0] > 900:
                S.CACHE[("erralert",)] = (time.time(), 0)
                try:
                    _ntfy_count()
                    requests.post(f"https://ntfy.sh/{topic}", data=f"{name.upper()} failed: {type(err).__name__}: {no_keys(err)[:160]}".encode("utf-8"),
                                  headers={"Title": "Research Terminal error", "Tags": "warning"}, timeout=10)
                except Exception:
                    pass
    except Exception:
        pass


@fn("store", "Price store status for the site owner", "STORE · STORE RUN", ticker=False, hidden=True)
def store_page(t="", a="", **kw):
    admins = {x.strip() for x in os.environ.get("RT_ADMIN", "").split(",") if x.strip()}
    if uid() and uid() not in admins:
        raise ValueError("This page is for the site owner.")
    ar = args(a)
    note = []
    if ar and ar[0] == "RUN":
        if _STORE["busy"]:
            note.append("Already running.")
        else:
            _STORE["busy"], _STORE["last_try"] = True, time.time()

            def go():
                try:
                    store_update(batch=int(ar[1]) if len(ar) > 1 and ar[1].isdigit() else 40)
                except Exception as e:
                    loop_log("price store", e)
                finally:
                    _STORE["busy"] = False
            threading.Thread(target=go, daemon=True).start()
            note.append("Started. It runs in the background; refresh this page in a few minutes.")
    info = {"last_run": "never", "last_count": ""}
    tick, bars, newest = 0, 0, ""
    if STORE_DB.exists():
        c = _store_conn()
        info.update({k: v for k, v in c.execute("SELECT k, v FROM meta")})
        tick, bars, newest = c.execute("SELECT COUNT(DISTINCT t), COUNT(*), MAX(d) FROM bars").fetchone()
        c.close()
    size = STORE_DB.stat().st_size / 1e6 if STORE_DB.exists() else 0
    return {"title": "Price store", "sub": "running" if _STORE["busy"] else "idle", "notes": note + [f"Last run: {info['last_run']}. Last try: {info.get('last_try', info['last_run'])} ({info.get('last_count', '')})."],
            "kpis": [kpi("Tickers stored", tick, "num0"), kpi("Daily bars", bars, "num0"), kpi("Newest bar", newest or "-", "text"), kpi("Size MB", size, "num1"),
                     kpi("Universe now", len(store_universe()), "num0")],
            "next": ["STORE RUN"], "source": "Saved each weekday after 5:30 PM Eastern by the background worker on the hosted site."}


def log_tail(name, n=40):
    """The newest lines of a log, also right after it started over."""
    lines = []
    for f in (ROOT / "logs" / (name + ".1"), ROOT / "logs" / name):
        try:
            lines += f.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
        except OSError:
            pass
    return lines[-n:][::-1]


def _since_words(sec):
    if sec is None:
        return "never"
    return f"{sec:.0f} s ago" if sec < 120 else f"{sec / 60:.0f} min ago" if sec < 5400 else f"{sec / 3600:.0f} h ago" if sec < 172800 else f"{sec / 86400:.0f} days ago"


def _memory():
    """[(what, megabytes)] of this site's processes, from Linux itself."""
    out = []
    for p_ in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            if (p_ / "cwd").resolve() != ROOT:
                continue
            mb = int(re.search(r"VmRSS:\s+(\d+)", (p_ / "status").read_text())[1]) / 1024
            out.append(("background" if b"jobs.py" in (p_ / "cmdline").read_bytes() else "web", mb))
        except (OSError, TypeError, ValueError):
            pass
    return sorted(out, key=lambda x: -x[1])


def health_blocks():
    """For the owner: is everything alive. Read from the site's own files, nothing is asked."""
    now, rows = time.time(), []

    def add(what, state, ok):
        rows.append({"w": what, "s": state, "ok": "OK" if ok else "Look here"})
    b = beat_read()
    busy = ", ".join(f"{k_} for {v // 60} min" for k_, v in sorted((b.get("busy") or {}).items(), key=lambda x: -x[1]) if v > 600)
    add("Background work", f"last round {_since_words(b['age'])}" + (f", still busy: {busy}" if busy else ""), b["age"] is not None and b["age"] < 300)
    src = sorted(src_all().items(), key=lambda kv: -(kv[1].get("bad", 0) if kv[1].get("bad", 0) > kv[1].get("ok", 0) else 0))
    for name, v in src:
        down = v.get("bad", 0) > v.get("ok", 0)
        ok = f"last good answer {_since_words(now - v['ok'] if v.get('ok') else None)}"
        add(name, f"failing for {_since_words(now - v['bad']).replace(' ago', '')} ({v.get('why', '')}), {ok}" if down else ok, not down)
    m = {}
    if STORE_DB.exists():
        try:
            c = _store_conn()
            m = dict(c.execute("SELECT k, v FROM meta WHERE k IN ('last_run', 'last_try', 'last_count')"))
            c.close()
        except Exception as e:
            loop_log("stats price store", e)
    late = not m.get("last_run") or m.get("last_try", "") > m["last_run"] or (dt.datetime.now() - dt.datetime.fromisoformat(m["last_run"])).days >= 4
    add("Nightly price store", f"last good run {m.get('last_run', 'never').replace('T', ' ')[:16]}, last try: {m.get('last_count', 'none')}", not late)
    try:
        k_ = json.loads((DATA / "backup.json").read_text(encoding="utf-8"))
        add("Backup", f"{_since_words(now - k_['at'])}, {k_['files']} files" + (f", missing or damaged: {', '.join(k_['bad'][:3])}" if k_.get("bad") else ""), not k_.get("bad") and now - k_["at"] < 2 * 86400)
    except Exception:
        add("Backup", "tools/backup.py has not run on this server", False)
    try:
        import rt_push
        good, lost = rt_push.today()
        people = len({v for v in _gread("push_owner.json", {}).values()})
        add("Alerts on phones and computers", f"{good} sent today, {lost} not taken, {people} {'person has' if people == 1 else 'people have'} them on", lost <= max(5, good * .2))
    except Exception as e:
        loop_log("stats alerts", e)
    free = disk_free()
    add("Free disk space", f"{free:.0f} GB" if free is not None else "unknown", free is None or free > 5)
    mem = _memory()
    if mem:
        add("Memory", f"{sum(x[1] for x in mem) / 1024:.1f} GB in all: " + ", ".join(f"{n_} {mb:,.0f} MB" for n_, mb in mem[:8]), True)
    return [table(rows, [("w", "What", "text"), ("s", "State", "text"), ("ok", "", "text")], "Is everything working")]


def own_check():
    """What the site found when it last checked its own numbers (rt_check.py)."""
    try:
        import rt_check
        return [rt_check.stats_block()]
    except Exception as e:
        loop_log("stats self check", e)
        return []


@fn("stats", "Usage stats for the site owner", "STATS", ticker=False, hidden=True)
def stats(t="", a="", **kw):
    admins = {x.strip() for x in os.environ.get("RT_ADMIN", "").split(",") if x.strip()}
    if uid() and uid() not in admins:
        raise ValueError("This page is for the site owner.")
    try:
        d = json.loads((DATA / "usage.json").read_text(encoding="utf-8"))
    except Exception:
        d = {}
    days = [{"date": k_, "calls": sum(v["calls"].values()), "users": len(v["users"]), "top": ", ".join(f"{n_.upper()} {c_}" for n_, c_ in sorted(v["calls"].items(), key=lambda x: -x[1])[:6] if n_ not in ("tape", "quote", "version"))}
            for k_, v in sorted(d.items(), reverse=True)[:30]]
    tot = {}
    for v in d.values():
        for n_, c_ in v["calls"].items():
            if n_ not in ("tape", "quote", "version", "whatsnew"):
                tot[n_] = tot.get(n_, 0) + c_
    pages = [{"p": n_.upper(), "c": c_} for n_, c_ in sorted(tot.items(), key=lambda x: -x[1])]
    try:
        errs = (ROOT / "logs" / "errors.log").read_text(encoding="utf-8").splitlines()[-25:][::-1]
    except Exception:
        errs = []
    return {"title": "STATS", "sub": "usage", "notes": [f"Phone messages sent today: {ntfy_used()} of about {ntfy_most()} that ntfy.sh takes in a day."], "blocks": health_blocks() + own_check() + [grid(table(days, [("date", "Day", "date"), ("users", "People", "num0"), ("calls", "Page loads", "num0"), ("top", "Most used", "text")], title="By day"),
                                                              table(pages, [("p", "Page", "text"), ("c", "Loads, last 60 days", "num0")], title="Most used pages")),
                                                         {"type": "text", "title": "Recent errors on pages", "text": "\n".join(errs) or "No errors logged.", "mono": True},
                                                         {"type": "text", "title": "Background work, newest first", "text": "\n".join(log_tail("alerts.log")) or "Nothing logged.", "mono": True}],
            "source": "Counts update every 25 page loads. Signed-in people only, no page content is recorded."}


# ------------------------------------------------------------------ SEC data layer (data.sec.gov, public, needs the identity line)
import threading as _th
_SEC_LOCK, _SEC_LAST = _th.Lock(), [0.0]


def _sec_turn():
    """Wait for this process's turn to ask the SEC: well under their 10 requests a second. A page gives up when the line is long,
    or everybody waiting would hold a thread that others need. The background jobs have time."""
    if not _SEC_LOCK.acquire(timeout=8 if uid() else -1):
        raise RuntimeError("Many people are asking for SEC filings right now. Try again in a minute.")
    try:
        wait = 0.4 - (time.time() - _SEC_LAST[0])
        if wait > 0:
            time.sleep(wait)
        _sec_all()
        _SEC_LAST[0] = time.time()
    finally:
        _SEC_LOCK.release()


def _sec_all(gap=0.15):
    """All processes together: never two requests to the SEC closer than this, or it closes the door for everybody here."""
    try:
        with glock("sec_turn"):
            f = DATA / "sec_turn"
            try:
                wait = gap - (time.time() - f.stat().st_mtime)
            except OSError:
                wait = 0
            if 0 < wait <= gap:
                time.sleep(wait)
            f.touch()
    except OSError:
        pass  # a full disk or no file handle: the pause of this process has to do


def sec_get(url, params=None, timeout=45, ok404=False):
    ua = {"User-Agent": rt_config.edgar_identity(), "Accept-Encoding": "gzip, deflate"}
    _sec_turn()
    r = requests.get(url, params=params, headers=ua, timeout=timeout)
    if ok404 and r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def sec_tickers():
    def load():
        j = sec_get("https://www.sec.gov/files/company_tickers.json")
        return [[int(v["cik_str"]), str(v["ticker"]).upper(), v.get("title", "")] for v in j.values()]
    rows = cached(("sectickers",), 86400, load, disk=True)
    t2c, c2t = {}, {}
    for cik, tk, title in rows:
        t2c.setdefault(tk, (cik, title))
        c2t.setdefault(cik, tk)
    return t2c, c2t


def cik_of(t):
    t2c, _ = sec_tickers()
    hit = t2c.get(t.upper()) or t2c.get(t.upper().replace(".", "-"))
    return hit[0] if hit else None


def sec_recent(cik):
    def load():
        j = sec_get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")
        r = j.get("filings", {}).get("recent", {})
        n = min(len(r.get("form", [])), 120)
        g = lambda k_: (r.get(k_) or [""] * n)[:n]
        return [{"acc": a_, "date": d_, "form": f_, "doc": p_, "desc": ds_, "items": it_} for a_, d_, f_, p_, ds_, it_ in
                zip(g("accessionNumber"), g("filingDate"), g("form"), g("primaryDocument"), g("primaryDocDescription"), g("items"))]
    return cached(("secrecent", int(cik)), 600, load)


def filing_url(cik, acc, doc):
    base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{str(acc).replace('-', '')}/"
    return base + doc if doc else base


KEY_FORMS = {"8-K", "10-K", "10-Q", "4", "SC 13D", "SC 13G", "SCHEDULE 13D", "SCHEDULE 13G", "S-1", "6-K", "20-F", "DEF 14A", "424B5", "S-3"}
ITEM_8K = {"1.01": "New material agreement", "1.02": "Agreement ended", "1.03": "Bankruptcy", "1.05": "Cybersecurity incident", "2.01": "Acquisition or sale completed",
           "2.02": "Earnings results", "2.03": "New debt", "2.05": "Restructuring", "2.06": "Impairment", "3.01": "Listing notice", "3.02": "Stock sold privately",
           "4.01": "Auditor change", "4.02": "Past financials unreliable", "5.01": "Change of control", "5.02": "Executive or director change", "5.03": "Bylaw change",
           "5.07": "Shareholder vote results", "7.01": "Investor disclosure", "8.01": "Other event"}
FORM_PLAIN = {"10-K": "Annual report", "10-Q": "Quarterly report", "4": "Insider trade", "SC 13D": "Activist stake", "SCHEDULE 13D": "Activist stake", "SC 13G": "Large holder",
              "SCHEDULE 13G": "Large holder", "S-1": "IPO or new stock registration", "S-3": "Shelf registration", "424B5": "Stock or debt offering", "DEF 14A": "Proxy statement",
              "6-K": "Foreign company update", "20-F": "Foreign annual report", "13F-HR": "Fund holdings", "144": "Insider plans to sell"}


def filing_what(f):
    if f["form"].startswith("8-K"):
        its = [ITEM_8K[i_.strip()] for i_ in str(f.get("items") or "").split(",") if i_.strip() in ITEM_8K]
        return ", ".join(dict.fromkeys(its)) or "Company announcement"
    return FORM_PLAIN.get(f["form"].replace("/A", ""), f.get("desc") or f["form"])


def sec_setup(title, sub):
    if uid():
        return {"title": title, "sub": sub, "blocks": [{"type": "text", "text": "SEC data is not switched on for this site yet. The site owner needs to finish setup."}], "source": "SEC EDGAR"}
    return need_identity(title, sub, "")


# ------------------------------------------------------------------ SCREEN: screener over every SEC filer (XBRL frames)
SCR_FLOW = {"rev": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax"],
            "ni": ["NetIncomeLoss"], "op": ["OperatingIncomeLoss"], "ocf": ["NetCashProvidedByUsedInOperatingActivities"], "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"]}
SCR_INST = {"cash": ["CashAndCashEquivalentsAtCarryingValue"], "eq": ["StockholdersEquity"], "liab": ["Liabilities"], "short": ["ShortTermBorrowings", "CommercialPaper"],
            "debt": ["LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations", "ConvertibleNotesPayable", "ConvertibleNotesPayableNoncurrent", "SeniorNotes", "NotesPayable"]}


def screen_base():
    y = dt.date.today().year

    def build():
        from concurrent.futures import ThreadPoolExecutor
        jobs = [("f", k_, tag, f"CY{yy}", yy) for k_, tags in SCR_FLOW.items() for tag in tags for yy in (y, y - 1, y - 2)]
        jobs += [("i", k_, tag, per, 0) for k_, tags in SCR_INST.items() for tag in tags for per in (f"CY{y}Q4I", f"CY{y}Q3I", f"CY{y}Q2I", f"CY{y}Q1I", f"CY{y - 1}Q4I")]

        missed = []

        def grab(job):
            kind, k_, tag, per, yy = job
            try:
                j = sec_get(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD/{per}.json", ok404=True)
                return job, (j or {}).get("data", [])
            except Exception:
                missed.append(job)
                return job, []
        with ThreadPoolExecutor(4) as ex:
            res = list(ex.map(grab, jobs))
        if not any(d for _, d in res):
            raise ValueError("The SEC data did not load. Try again in a minute.")
        flow, inst, names = {}, {}, {}
        for (kind, k_, tag, per, yy), data in res:
            for d in data:
                cik = d["cik"]
                names[cik] = d.get("entityName", "")
                if kind == "f":
                    slot = flow.setdefault(cik, {}).setdefault(yy, {})
                    if k_ not in slot:  # tags are listed in order of preference
                        slot[k_] = d["val"]
                        if k_ == "rev":
                            slot["end"] = d.get("end", "")
                else:
                    cur = inst.setdefault(cik, {}).get(k_)
                    if cur is None or d.get("end", "") > cur[0]:
                        inst[cik][k_] = (d.get("end", ""), d["val"])
        _, c2t = sec_tickers()
        out = []
        for cik, yrs in flow.items():
            tk = c2t.get(cik)
            ly = max((yy for yy in yrs if yrs[yy].get("rev")), default=None)
            if not tk or ly is None:
                continue
            a_, b_ = yrs[ly], yrs.get(ly - 1, {})
            rev, prev = a_["rev"], b_.get("rev")
            if not rev or rev <= 0:
                continue
            ni, opi, ocf, capex = a_.get("ni"), a_.get("op"), a_.get("ocf"), a_.get("capex")
            fcf = ocf - (capex or 0) if ocf is not None else None
            i_ = inst.get(cik, {})
            cash, eq, debt, short, liab = (i_.get(k_, (None, None))[1] for k_ in ("cash", "eq", "debt", "short", "liab"))
            owes = None if debt is None and short is None else (debt or 0) + (short or 0)
            out.append([tk, names.get(cik, ""), rev, (rev / prev - 1) * 100 if prev and prev > 1e7 else None, ni / rev * 100 if ni is not None else None,
                        opi / rev * 100 if opi is not None else None, fcf / rev * 100 if fcf is not None else None,
                        ni / eq * 100 if ni is not None and eq and eq > 0 else None, cash - owes if cash is not None and owes is not None else None,
                        a_.get("end", ""), 1 if (ni is not None and ni > 0 and b_.get("ni") is not None and b_["ni"] < 0) else 0,
                        cash if owes is None and cash is not None and liab is not None and cash >= liab else None])  # no debt reported, and the cash covers everything it owes
        if missed:  # a year or a number is missing for every company
            loop_log("screener", RuntimeError(f"{len(missed)} of {len(jobs)} SEC tables did not come"))
            raise Half(out, 1800)
        return out
    if not _saved(("screenbase4",)):  # the first time after an update: last week's list now, the new one behind the page
        old = _saved_value(("screenbase3",))
        if old:
            _bg(("screenbase4",), lambda: cached(("screenbase4",), 20 * 3600, build, disk=True, swr=45 * 86400))
            return old
    return cached(("screenbase4",), 20 * 3600, build, disk=True, swr=45 * 86400)


SCR_VIEWS = {"Fast growers": ("Sales up 25% to 300%, at least $250M in sales (bigger jumps are usually a tiny base or a merger)", lambda r: r["rev"] >= 2.5e8 and 25 <= (r["g"] or -1) <= 300, "g"),
             "Profitable growth": ("Sales up 15%+, keeps 15%+ of sales as profit, $250M+ sales", lambda r: r["rev"] >= 2.5e8 and (r["g"] or -1) >= 15 and (r["nm"] or -1) >= 15, "g"),
             "Cash machines": ("Turns 20%+ of sales into free cash, $500M+ sales", lambda r: r["rev"] >= 5e8 and (r["fm"] or -1) >= 20, "fm"),
             "High margin": ("Operating margin 30%+, $500M+ sales", lambda r: r["rev"] >= 5e8 and (r["om"] or -1) >= 30, "om"),
             "Net cash": ("Profitable, more cash than debt, cash pile over half a year of sales. A dash means the company reports no debt under the usual names: it is only listed when its cash covers everything it owes",
                          lambda r: r["rev"] >= 1e8 and (r["nm"] or -1) > 0 and (r["nc"] or r.get("clear") or -1) >= 0.5 * r["rev"], "nc"),
             "Turnarounds": ("Lost money last year, profitable this year, $100M+ sales, biggest first (one-off gains over 60% of sales left out)", lambda r: r["rev"] >= 1e8 and r["turn"] and (r["nm"] or 0) <= 60, "rev")}


def scr_saved_file():
    return udir() / "screens.json"


def scr_saved():
    return own_read(scr_saved_file(), {})


@fn("screen", "Stock screener: filter every US-listed company on growth, margins and cash", "SCREEN · SCREEN CUSTOM minSales$M minGrowth% minMargin% minFCF%", ticker=False, group="Markets")
def screen(t="", a="", view="", **kw):
    if not has_identity():
        return sec_setup("SCREEN", "stock screener")
    ar = args(a)
    saved = scr_saved()
    msg = ""
    if ar and ar[0] == "DROP" and len(ar) > 1:
        nm = "-".join(ar[1:])
        if saved.pop(nm, None) is not None:
            wjson(scr_saved_file(), saved)
            msg = f"Deleted your screen {nm}."
        ar, view = [], ""
    if ar and ar[0] == "CUSTOM" and len(ar) > 5 and (not view or view.upper() in ("CUSTOM", "-".join(ar[5:])[:20])):
        nm = "-".join(ar[5:])[:20]
        vals = [num(x) for x in ar[1:5]]
        if nm and nm not in [v_.upper() for v_ in SCR_VIEWS] + ["CUSTOM"]:
            if len(saved) >= 10 and nm not in saved:
                raise ValueError("You can save up to 10 screens. Delete one first with SCREEN DROP name.")
            saved[nm] = vals
            wjson(scr_saved_file(), saved)
            msg = f"Saved as {nm}. It is now a tab at the top of this page."
            view = nm
            ar = ["CUSTOM"] + ar[1:5]
    elif (view or "").upper() in saved:
        view = view.upper()
        ar = ["CUSTOM"] + ["" if x is None else f"{x:g}" for x in saved[view]]
    all_views = list(SCR_VIEWS) + list(saved) + ["Custom"]
    view = next((v for v in all_views if v.upper() == (view or "").upper()), "") or ("Custom" if ar and ar[0] == "CUSTOM" else "Fast growers")
    if view in saved:
        ar = ["CUSTOM"] + ["" if x is None else f"{x:g}" for x in saved[view]]
    keys = ("t", "name", "rev", "g", "nm", "om", "fm", "roe", "nc", "fy", "turn", "clear")
    rows = [dict(zip(keys, r)) for r in screen_base()]
    v = [num(x) if x != "" else None for x in ar[1:5]] if ar and ar[0] == "CUSTOM" else []
    v += [None] * (4 - len(v))
    mins = {"rev": (v[0] if v[0] is not None else 100) * 1e6, "g": v[1], "nm": v[2], "fm": v[3]}
    if view == "Custom" or view in saved:
        desc = "Your own filter" if view == "Custom" else f"Your saved screen {view}"
        test = lambda r: r["rev"] >= mins["rev"] and all(mins[k_] is None or (r[k_] is not None and r[k_] >= mins[k_]) for k_ in ("g", "nm", "fm"))
        sort = "g" if mins["g"] is not None else "fm" if mins["fm"] is not None else "nm" if mins["nm"] is not None else "rev"
    else:
        desc, test, sort = SCR_VIEWS[view]
    hits = sorted([r for r in rows if test(r) and (r["g"] is None or r["g"] < 2000)], key=lambda r: (r[sort] is None, -(r[sort] or 0)))
    show = hits[:75]
    for r in show:
        r["_cmd"] = f"{r['t']} DES"
    cols = [("t", "Ticker", "cmd"), ("name", "Company", "text"), ("rev", "Sales", "big"), ("g", "Sales growth", "spct1"), ("nm", "Net margin", "spct1"), ("om", "Operating margin", "spct1"),
            ("fm", "Free cash margin", "spct1"), ("roe", "Return on equity", "spct1"), ("nc", "Cash minus debt", "big"), ("fy", "Year ended", "date")]
    f_ = form("SCREEN CUSTOM {rev} {g} {nm} {fm}", [("rev", "Minimum sales, $ millions", f"{v[0]:g}" if v[0] is not None else "100"), ("g", "Minimum sales growth %", f"{v[1]:g}" if v[1] is not None else ""),
                                                   ("nm", "Minimum net margin %", f"{v[2]:g}" if v[2] is not None else ""), ("fm", "Minimum free cash margin %", f"{v[3]:g}" if v[3] is not None else ""),
                                                   ("save", "Name to save it under (optional)", view if view in saved else "")], "Run my filter")
    f_["cmd"] = "SCREEN CUSTOM {rev} {g} {nm} {fm} {save}"
    notes_s = ([msg] if msg else [])
    return {"title": "SCREEN", "sub": view.lower(), "tabs": [{"param": "view", "options": all_views, "current": view}],
            "next": [f"SCREEN DROP {view}"] if view in saved else [],
            "notes": notes_s + [f"{desc}. {len(hits):,} of {len(rows):,} companies match" + (", showing the top 75." if len(hits) > 75 else ".") + " Click a row to open the company."],
            "blocks": ([f_] if view == "Custom" or view in saved else []) + [table(show, cols) if show else {"type": "text", "text": "Nothing matches. Loosen the filter."}],
            "source": "Built from each company's latest annual report filed with the SEC (XBRL). Fundamentals only, no prices, so check valuation on the company page. A starting list, not a recommendation."}


# ------------------------------------------------------------------ SRCH: search inside SEC filings
SRCH_FORMS = {"All": "", "Annual and quarterly": "10-K,10-Q", "Announcements (8-K)": "8-K", "Offerings": "S-1,S-3,424B5", "Proxies": "DEF 14A"}
SRCH_RANGE = {"3M": 92, "1Y": 366, "5Y": 1830}


@fn("srch", "Search the text of SEC filings for any word or phrase", "SRCH going concern · AAPL SRCH tariff", ticker=False, group="Markets")
def srch(t="", a="", text="", forms="", range="", **kw):
    q = (text or kw.get("raw") or a or "").strip().strip('"')
    t = (t or "").upper().strip()
    forms = forms if forms in SRCH_FORMS else "All"
    rng = range if range in SRCH_RANGE else "1Y"
    f_ = form("{ticker} SRCH {text}", [("text", "Word or phrase to find", q), ("ticker", "Only this company (optional ticker)", t)], "Search filings")
    tabs = [{"param": "forms", "options": list(SRCH_FORMS), "current": forms}, {"param": "range", "options": list(SRCH_RANGE), "current": rng}]
    base = {"title": (t + " " if t else "") + "SRCH", "sub": "search inside filings", "tabs": tabs, "params": {"text": q}, "source": "SEC EDGAR full-text search. Covers filings from 2001 on."}
    if not has_identity():
        return sec_setup("SRCH", "search inside filings")
    if not q:
        return {**base, "notes": ["Type a word or phrase, for example: going concern, tariff, share repurchase, material weakness."], "blocks": [f_]}
    end = dt.date.today()
    p = {"q": f'"{q}"' if " " in q else q, "dateRange": "custom", "startdt": (end - dt.timedelta(days=SRCH_RANGE[rng])).isoformat(), "enddt": end.isoformat()}
    if SRCH_FORMS[forms]:
        p["forms"] = SRCH_FORMS[forms]
    if t:
        cik = cik_of(t)
        if not cik:
            raise ValueError(f"{t} was not found among SEC-registered tickers.")
        p["ciks"] = f"{cik:010d}"
    j = cached(("srch2", undated(sorted(p.items()))), 900, lambda: sec_get("https://efts.sec.gov/LATEST/search-index", params=p))
    hits = (j.get("hits") or {}).get("hits") or []
    total = ((j.get("hits") or {}).get("total") or {}).get("value", len(hits))
    items = []
    for h in hits[:50]:
        src = h.get("_source", {})
        adsh, _, fname = str(h.get("_id", "")).partition(":")
        cik = (src.get("ciks") or ["0"])[0]
        who = str((src.get("display_names") or [""])[0]).split("  (CIK")[0].split(" (CIK")[0]
        items.append({"title": f"{who}  ·  {src.get('form', '')}  ·  {src.get('file_date', '')}", "url": filing_url(cik, adsh, fname),
                      "meta": (FORM_PLAIN.get(str(src.get("form", "")).replace("/A", ""), src.get("file_description") or "") + (f", period ending {src['period_ending']}" if src.get("period_ending") else "")).strip(", ")})
    note = f'{total:,} filings mention "{q}"' + (f" from {t}" if t else "") + f" in the last {rng}." + (" Showing the first 50. This matches the words anywhere in a filing, so some hits use them in another sense. Narrow it with the tabs or a company." if total > 50 else "")
    return {**base, "notes": [note], "blocks": [f_, {"type": "links", "items": items} if items else {"type": "text", "text": "No filings matched. Try a different word, a longer period, or remove the company."}]}


# ------------------------------------------------------------------ FEED: latest SEC filings for my watchlist and portfolio
def my_filers(limit=25):
    names = list(dict.fromkeys(port_tickers() + wl_all()))
    out = []
    for n_ in names:
        if any(ch in n_ for ch in "^=") or n_.endswith("-USD"):
            continue
        cik = cik_of(n_)
        if cik:
            out.append((n_, cik))
        if len(out) >= limit:
            break
    return out


@fn("feed", "Latest SEC filings from the companies you follow", "FEED", ticker=False, group="Portfolio")
def feed(t="", a="", show="", **kw):
    if not has_identity():
        return sec_setup("FEED", "latest filings")
    opts = ["Key filings", "Announcements", "Insider trades", "Everything"]
    show = show if show in opts else "Key filings"
    mine = my_filers()
    if not mine:
        return {"title": "FEED", "sub": "latest filings", "blocks": [{"type": "text", "text": "Add stocks to your watchlist or portfolio and their new SEC filings show up here."}], "next": ["WL", "PORT"], "source": "SEC EDGAR"}
    since = (dt.date.today() - dt.timedelta(days=45)).isoformat()

    def one(x):
        try:
            return x, sec_recent(x[1])
        except Exception:
            return x, []
    res = pmap(one, mine, 4)
    rows = []
    for (tk, cik), fl in res:
        for f in fl:
            if f["date"] < since:
                continue
            base_form = f["form"].replace("/A", "")
            if show == "Key filings" and (base_form not in KEY_FORMS or base_form == "4"):
                continue
            if show == "Announcements" and not base_form.startswith("8-K"):
                continue
            if show == "Insider trades" and base_form not in ("4", "144"):
                continue
            rows.append({"date": f["date"], "t": tk, "form": f["form"], "what": filing_what(f), "open": filing_url(cik, f["acc"], f["doc"])})
    rows = sorted(rows, key=lambda r: r["date"], reverse=True)[:80]
    cols = [("date", "Filed", "date"), ("t", "Ticker", "cmd"), ("form", "Form", "text"), ("what", "What it is", "text"), ("open", "", "link")]
    return {"title": "FEED", "sub": "latest filings", "tabs": [{"param": "show", "options": opts, "current": show}],
            "notes": [f"Last 45 days, from {len(mine)} companies in your watchlist and portfolio. Want a phone alert the moment one files? Use Alerts."], "next": ["ALRT", "WL", "PORT"],
            "blocks": [table(rows, cols) if rows else {"type": "text", "text": "Nothing filed in this category in the last 45 days."}], "source": "SEC EDGAR, refreshed every 10 minutes."}


# ------------------------------------------------------------------ filing alerts (new SEC filing -> phone), shown inside ALRT
def falerts_file():
    return udir() / "filing_alerts.json"


def falerts_load():
    return own_read(falerts_file(), {})


def falerts_save(d):
    wjson(falerts_file(), d)


def devices_on():
    import rt_push
    return bool(rt_push.devices())


def check_filing_alerts_user():
    d = falerts_load()
    if not d:
        return
    changed = False
    for tk, st in list(d.items()):
        try:
            fl = sec_recent(st["cik"])
        except Exception:
            continue
        new = []
        for f in fl:
            if f["acc"] == st.get("last"):
                break
            new.append(f)
        if not fl or not new:
            continue
        lost = False
        if st.get("last"):
            for f in [x for x in new if x["form"].replace("/A", "") in KEY_FORMS][:3][::-1]:
                try:
                    notify(f"{tk} filed {f['form']}", f"{filing_what(f)}. Filed {f['date']}." + (f"\n{filing_url(st['cik'], f['acc'], f['doc'])}" if not devices_on() else ""), "page_facing_up", f"{tk} CF", f["acc"])
                    st["last"], changed = f["acc"], True
                except ValueError:  # about this one person: no device, or enough for today
                    pass
                except Exception as e:  # nobody took it: once more in the next round, for about an hour
                    loop_log("filing alert", e)
                    lost = True
                    break
        st["tries"] = st.get("tries", 0) + 1 if lost else 0
        if lost and st["tries"] < 6:
            changed = True
            continue
        st["last"], st["tries"], changed = fl[0]["acc"], 0, True
    if changed:
        with S.LOCK:
            cur = falerts_load()
            for tk, st in d.items():
                if tk in cur:
                    cur[tk]["last"], cur[tk]["tries"] = st.get("last"), st.get("tries", 0)
            falerts_save(cur)


# ------------------------------------------------------------------ BOND: QuantLib, OPT: plain formula
@fn("bond", "Bond price, duration, convexity", "BOND coupon% years yield%   e.g. BOND 4 10 4.5", ticker=False, group="Calculators")
def bond(t="", a="", **kw):
    v = [num(x) for x in args(a)]
    if len(v) < 3 or None in v[:3]:
        v = [4.0, 10.0, 4.5]
    coupon, years, ytm = v[:3]
    import QuantLib as ql
    today = ql.Date.todaysDate()
    ql.Settings.instance().evaluationDate = today
    dc = ql.ActualActual(ql.ActualActual.Bond)
    sched = ql.Schedule(today, today + ql.Period(int(round(years * 12)), ql.Months), ql.Period(ql.Semiannual), ql.UnitedStates(ql.UnitedStates.GovernmentBond),
                        ql.Unadjusted, ql.Unadjusted, ql.DateGeneration.Backward, False)
    b = ql.FixedRateBond(0, 100.0, sched, [coupon / 100], dc)
    rate = ql.InterestRate(ytm / 100, dc, ql.Compounded, ql.Semiannual)
    price = b.cleanPrice(ytm / 100, dc, ql.Compounded, ql.Semiannual)
    md = ql.BondFunctions.duration(b, rate, ql.Duration.Modified)
    ys = [ytm + d / 4 for d in range(-12, 13)]
    c = chart([{"type": "scatter", "x": ys, "y": [b.cleanPrice(y / 100, dc, ql.Compounded, ql.Semiannual) for y in ys], "line": {"color": AMBER, "width": 2}}],
              {"xaxis": {"title": "Yield %"}, "yaxis": {"title": "Clean price"}}, 280, "Price vs yield")
    k = [kpi("Clean price", price, "num4"), kpi("Modified duration", md), kpi("Macaulay duration", ql.BondFunctions.duration(b, rate, ql.Duration.Macaulay)),
         kpi("Convexity", ql.BondFunctions.convexity(b, rate)), kpi("Price move per +100bp", -md * price / 100, "snum2")]
    f_ = form("BOND {c} {y} {ytm}", [("c", "Coupon %", f"{coupon:g}"), ("y", "Years to maturity", f"{years:g}"), ("ytm", "Yield %", f"{ytm:g}")], "Calculate")
    return {"title": f"BOND {coupon:g} {years:g} {ytm:g}", "sub": "fixed-rate bond", "kpis": k, "blocks": [f_, c], "source": "QuantLib, semiannual coupons, Act/Act, face 100"}


def bs_price(call, S_, K, T_, iv, r=0.045, q=0.0):
    """Black-Scholes with dividends: price, delta, gamma, vega (per 1.00 of volatility), theta (per year), rho (per 1.00 of rate). With no time left, what it is worth if used."""
    w, N_ = 1.0 if call else -1.0, lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    if T_ <= 0 or iv <= 0:
        v = max(w * (S_ * math.exp(-q * max(T_, 0)) - K * math.exp(-r * max(T_, 0))), 0.0)
        return v, w if v else 0.0, 0.0, 0.0, 0.0, 0.0
    sq = iv * math.sqrt(T_)
    d1 = (math.log(S_ / K) + (r - q + iv * iv / 2) * T_) / sq
    d2, pdf, dq, dr = d1 - sq, math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi), math.exp(-q * T_), math.exp(-r * T_)
    return (w * (S_ * dq * N_(w * d1) - K * dr * N_(w * d2)), w * dq * N_(w * d1), dq * pdf / (S_ * sq), S_ * dq * pdf * math.sqrt(T_),
            -S_ * dq * pdf * iv / (2 * math.sqrt(T_)) - w * r * K * dr * N_(w * d2) + w * q * S_ * dq * N_(w * d1), w * K * T_ * dr * N_(w * d2))


@fn("opt", "Option price and greeks (Black-Scholes)", "OPT C|P spot strike vol% time [rate%] [div%]   time in days (7D) or years (0.5)   e.g. OPT C 100 100 20 7D", ticker=False, group="Calculators")
def opt(t="", a="", **kw):
    ar = args(a)
    time_ = lambda x: num(str(x).upper().removesuffix("D"))
    if len(ar) < 5 or any(num(x) is None for x in ar[1:4]) or time_(ar[4]) is None or num(ar[1]) <= 0 or num(ar[2]) <= 0:
        ar = ["C", "100", "100", "20", "30D", "4.5"]
    spot, strike, vol = (num(x) for x in ar[1:4])
    in_days = str(ar[4]).upper().endswith("D")
    days = min(36500.0, max(0.0, time_(ar[4]) * (1 if in_days else 365)))
    more = [num(x) for x in ar[5:]]
    rate = more[0] if more and more[0] is not None else 4.5
    div = more[1] if len(more) > 1 and more[1] is not None else 0.0
    call, years = ar[0].startswith("C"), days / 365
    price = lambda s_: bs_price(call, s_, strike, years, max(vol, 0) / 100, rate / 100, div / 100)
    v, delta, gamma, vega, theta, rho = price(spot)
    # a short option moves in a small range, a long one in a wide one
    wide = min(0.4, max(0.04, abs(strike / spot - 1) * 1.5, 4 * max(vol, 1) / 100 * math.sqrt(max(years, 1 / 365))))
    xs = [spot * (1 - wide + i * wide / 30) for i in range(61)]
    payoff = [max(x - strike if call else strike - x, 0) for x in xs]
    c = chart([{"type": "scatter", "x": xs, "y": [price(x)[0] for x in xs], "name": "Value today", "line": {"color": AMBER, "width": 2}},
               {"type": "scatter", "x": xs, "y": payoff, "name": "Payoff at expiry", "line": {"color": WHITE, "dash": "dot", "width": 1}}],
              {"showlegend": True, "legend": {"orientation": "h", "y": 1.15}, "xaxis": {"title": "Stock price"}}, 280)
    k = [kpi("Call" if call else "Put", v, "num4"), kpi("Delta", delta, "num4"), kpi("Gamma", gamma, "num4"),
         kpi("Vega per 1 vol pt", vega / 100, "num4"), kpi("Theta per day", theta / 365, "num4"), kpi("Rho per 1%", rho / 100, "num4")]
    f_ = form("OPT {kind} {spot} {strike} {vol} {days}D {rate}", [("kind", "C = call, P = put", ar[0][0]), ("spot", "Stock price", f"{spot:g}"), ("strike", "Strike", f"{strike:g}"),
                                                                 ("vol", "Volatility %", f"{vol:g}"), ("days", "Days to expiry", f"{round(days, 2):g}"), ("rate", "Interest rate %", f"{rate:g}")], "Calculate")
    notes = ["No time left: this is what the option is worth if it is used now."] if days <= 0 else ["Parts of a day work too: 0.1 is about two and a half hours."] if days < 3 else []
    return {"title": "OPT " + " ".join(ar), "sub": "European option", "kpis": k, "notes": notes, "blocks": [f_, c], "source": f"Black-Scholes-Merton, rate {rate:g}%, dividend yield {div:g}%"}


# ------------------------------------------------------------------ ALRT: price alerts


def ntfy_topic():
    rt_config.load_env()
    v = os.environ.get("NTFY_TOPIC", "").strip()
    if v and not uid():
        return v
    if not topic_file().exists():
        topic_file().write_text("rt-" + secrets.token_hex(10), encoding="utf-8")
    return topic_file().read_text(encoding="utf-8").strip()


def load_alerts():
    return own_read(alerts_file(), [])


def save_alerts(a):
    wjson(alerts_file(), a, indent=1)


NTFY_EACH, NTFY_TESTS = 30, 3  # phone messages and test messages one person may cause in a day


def ntfy_most():
    """What ntfy.sh takes from one address in a day, all members together. The one place for this number (RT_NTFY_DAY in settings.txt changes it)."""
    v = os.environ.get("RT_NTFY_DAY", "").strip()
    return int(v) if v.isdigit() and int(v) else 250


def ntfy_used():
    d = _gread("ntfy_day.json", {})
    return d.get("n", 0) if d.get("day") == dt.date.today().isoformat() else 0


def _ntfy_count():
    """One more message leaves this server. The owner hears about it once a day when most of the day's messages are gone."""
    today = dt.date.today().isoformat()
    with glock("ntfy_day"):
        d = _gread("ntfy_day.json", {})
        if d.get("day") != today:
            d = {"day": today, "n": 0}
        d["n"] += 1
        tell = d["n"] >= ntfy_most() * 0.8 and not d.get("told")
        if tell:
            d["told"] = 1
        wjson(DATA / "ntfy_day.json", d)
    if tell:
        owner_push("Phone alerts are running out", f"{d['n']} of about {ntfy_most()} messages a day are used. After that ntfy.sh may refuse alerts until tomorrow.")


def ntfy_test_ok():
    if not hosted():
        return
    if ntfy_used() >= ntfy_most() * 0.8:
        raise ValueError("No more test messages today, so that real alerts still get through. Your alerts keep working.")
    if not a_day("ntfy_test", NTFY_TESTS):
        raise ValueError(f"You have sent {NTFY_TESTS} test messages today. Your alerts keep working, the next test is possible tomorrow.")


class NoDevice(ValueError):
    """There is nobody to send it to: no phone or computer is set up for alerts."""


PUSH_EACH = 60  # alerts one person gets on their own devices in a day


def ntfy_on():
    """Does this person get alerts through the ntfy app? Whoever had alerts before the site could send them itself does (rt_push.carry_over),
    everybody else only after asking for it on the Alerts page."""
    if not hosted():
        return True
    if not (DATA / "ntfy_moved").exists():
        import rt_push
        rt_push.carry_over()
    return (udir() / "ntfy_on").exists()


def notify(title, msg, tags="chart_with_upwards_trend", page="ALRT", mark=""):
    """To this person's own phones and computers. The ntfy app is the second way, for those who use it. page opens when the alert is tapped,
    a newer alert with the same mark takes the place of the older one."""
    import rt_push
    if rt_push.devices():
        if uid() and not a_day("push", PUSH_EACH, look=True):
            raise ValueError(f"You had {PUSH_EACH} alerts today, the most for one account. The next ones come tomorrow.")
        if rt_push.send(title, msg, page, mark):
            if uid():
                a_day("push", PUSH_EACH)
            return
    if ntfy_on():
        return _ntfy(title, msg, tags)
    if rt_push.devices():
        raise RuntimeError("The alert service of the browser did not take it.")
    raise NoDevice("No phone or computer is set up for alerts yet. Turn them on at the top of this page.")


def _ntfy(title, msg, tags="chart_with_upwards_trend"):
    if hosted() and uid() and not a_day("ntfy", NTFY_EACH, look=True):
        raise ValueError(f"You had {NTFY_EACH} phone messages today, the most for one account. The next ones come tomorrow.")
    r = requests.post(f"https://ntfy.sh/{ntfy_topic()}", data=msg.encode("utf-8"), headers={"Title": title, "Tags": tags, "Priority": "high"}, timeout=20)
    r.raise_for_status()
    if hosted():  # only what really went out counts, or an hour without ntfy would use up the day
        if uid():
            a_day("ntfy", NTFY_EACH)
        _ntfy_count()


def last_price(t):
    try:
        p = yft(t).fast_info["last_price"]
        if p and not math.isnan(p):
            return float(p)
    except Exception:
        pass
    return float(yft(t).history(period="1d", interval="1m")["Close"].iloc[-1])


def no_keys(text):
    """An error text may hold the address that was asked, and with it a key."""
    text = re.sub(r"(?i)((?:api_?key|token|secret|password|key)=)[^&\s'\"]+", r"\1...", str(text))
    text = re.sub(r"(/api/webhooks/\d+/)[\w-]+", r"\1...", text)
    for k_ in ("FRED_API_KEY", "DISCORD_BOT_TOKEN", "ANTHROPIC_API_KEY", "RESEND_API_KEY", "DISCORD_CLIENT_SECRET"):
        v = os.environ.get(k_, "").strip()
        if len(v) > 7:
            text = text.replace(v, "...")
    return text


def log_room(f):
    """A full log makes room for a new one and stays as NAME.log.1: the beginning of a long outage says the most."""
    try:
        if f.stat().st_size > 400000:
            os.replace(f, f.with_name(f.name + ".1"))
    except OSError:
        pass


def loop_log(where, e):
    """Alert-loop errors go to logs/alerts.log (one line each, file kept small)."""
    try:
        f = ROOT / "logs" / "alerts.log"
        f.parent.mkdir(exist_ok=True)
        log_room(f)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {where}: {type(e).__name__}: {no_keys(e)[:300]}\n")
    except Exception:
        pass


def digest_file():
    return udir() / "digest.json"


def digest_load():
    return own_read(digest_file(), {})


def digest_save(d):
    wjson(digest_file(), d)


def now_ct():
    from zoneinfo import ZoneInfo
    return dt.datetime.now(ZoneInfo("America/Chicago"))


def build_digest():
    """Plain-text morning summary for the current user: futures, their movers, today's earnings and Fed, new filings."""
    today = now_ct().date()
    lines = []
    try:
        fut = perf_rows(["ES=F", "NQ=F", "^VIX", "^TNX"], closes(["ES=F", "NQ=F", "^VIX", "^TNX"], "1mo"))
        lines.append("Before the open: " + ", ".join(f"{NICE.get(r['t'], r['t'])} {r['d1']:+.1f}%" for r in fut if r["d1"] is not None))
    except Exception:
        pass
    mine = [x for x in dict.fromkeys(port_tickers() + wl_all()) if not any(ch in x for ch in "^=") and not x.endswith("-USD")][:30]
    if mine:
        try:
            rows = [r for r in perf_rows(mine, closes(mine, "1mo")) if r["d1"] is not None]
            rows.sort(key=lambda r: -abs(r["d1"]))
            if rows:
                lines.append("Your biggest moves last session: " + ", ".join(f"{r['t']} {r['d1']:+.1f}%" for r in rows[:4]))
        except Exception:
            pass
        ern_today = []
        for x in mine:
            try:
                if earnings_date(x) == today.isoformat():
                    ern_today.append(x)
            except Exception:
                pass
        if ern_today:
            lines.append("Reporting earnings today: " + ", ".join(ern_today))
    try:
        if today.isoformat() in fomc_dates():
            lines.append("Fed decision today at 2:00 pm New York time.")
    except Exception:
        pass
    if has_identity():
        follow = list(dict.fromkeys(list(falerts_load()) + mine))[:25]
        since = (today - dt.timedelta(days=3 if today.weekday() == 0 else 1)).isoformat()
        news = []
        for x in follow:
            try:
                cik = cik_of(x)
                if not cik:
                    continue
                for f in sec_recent(cik):
                    if f["date"] < since:
                        break
                    if f["form"].replace("/A", "") in KEY_FORMS:
                        news.append(f"{x} {f['form']} ({filing_what(f)})")
            except Exception:
                continue
        if news:
            lines.append("New SEC filings: " + "; ".join(news[:6]) + (f" and {len(news) - 6} more" if len(news) > 6 else ""))
    if not lines:
        lines.append("Nothing came back from the data sources this morning.")
    return f"Morning digest, {today:%a %b} {today.day}", "\n".join(lines)


def check_digest_user():
    d = digest_load()
    if not d.get("on"):
        return
    n = now_ct()
    if n.weekday() >= 5 or d.get("last") == n.date().isoformat():
        return
    hh, mm = (int(x) for x in str(d.get("time", "07:30")).split(":"))
    if (n.hour, n.minute) < (hh, mm) or (n.hour, n.minute) > (hh + 3, mm):
        return
    d["last"] = n.date().isoformat()
    digest_save(d)
    title, body = build_digest()
    try:
        notify(title, body, "sunrise", "PREP", "digest")
    except NoDevice:
        pass


_WARM = {"last": 0.0, "busy": False, "lists": 0.0, "clean": 0.0}


_VISIT = {"t": 0.0}


def note_visit():
    """Remember that somebody is using the site right now (only the time), so the background jobs can rest when nobody is."""
    now = time.time()
    if now - _VISIT["t"] < 60 or not hosted():
        return
    _VISIT["t"] = now
    try:
        (DATA / "lastvisit").touch()
    except Exception:
        pass


def quiet_for():
    """Seconds since anybody opened something."""
    try:
        return time.time() - (DATA / "lastvisit").stat().st_mtime
    except Exception:
        return 1e9


def seen_ticker(t):
    """Count which stocks get opened (a number per ticker, never who), so the background jobs can keep the popular ones ready."""
    try:
        t = str(t or "").upper().strip()
        if not hosted() or not TICKER_RE.fullmatch(t):
            return
        p_ = S.__dict__.setdefault("POP", {})
        p_[t] = p_.get(t, 0) + 1
        if sum(p_.values()) < 8:
            return
        got, S.__dict__["POP"] = p_, {}
        f = DATA / "popular.json"
        try:
            old = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            old = {}
        new = {k_: v * 0.97 for k_, v in old.items()}  # older interest fades
        for k_, v in got.items():
            new[k_] = new.get(k_, 0) + v
        wjson(f, dict(sorted(new.items(), key=lambda kv: -kv[1])[:200]))
    except Exception:
        pass


def popular_tickers(n=12):
    try:
        d = json.loads((DATA / "popular.json").read_text(encoding="utf-8"))
        return [k_ for k_, _v in sorted(d.items(), key=lambda kv: -kv[1])[:n]]
    except Exception:
        return []


def active_list_tickers(cap=150):
    """Tickers on the open watchlist and portfolio of everyone who used the site today or yesterday, most shared first."""
    try:
        d = json.loads((DATA / "usage.json").read_text(encoding="utf-8"))
        ids = {u for k_ in sorted(d)[-2:] for u in d[k_].get("users", [])}
    except Exception:
        return []
    n = {}
    for u in ids:
        mine = set()
        try:
            w = json.loads((DATA / "users" / u / "watchlists.json").read_text(encoding="utf-8"))
            mine |= set(w["lists"].get(w.get("active"), []))
        except Exception:
            pass
        try:
            mine |= {str(x).upper().strip() for x in pd.read_csv(DATA / "users" / u / "portfolio.csv", comment="#")["ticker"].tolist()}
        except Exception:
            pass
        for t_ in mine:
            if TICKER_RE.fullmatch(t_):
                n[t_] = n.get(t_, 0) + 1
    return sorted(n, key=lambda t_: -n[t_])[:cap]


# ---------- ready before anyone asks: shared pages on a schedule, the other tabs of a stock somebody opened, popular stocks at night
def yahoo_resting(rest=1800):
    """True for half an hour after Yahoo told us to slow down: then only real visitors, price alerts and practice orders ask it for anything.
    What visitors see first starts again after ten minutes."""
    try:
        return time.time() - (DATA / "yahoo_rest").stat().st_mtime < rest
    except Exception:
        return False


def _note_limit(e):
    if "RateLimit" in type(e).__name__ or "Too Many Requests" in str(e) or "429" in str(e)[:80]:
        try:
            (DATA / "yahoo_rest").touch()
        except Exception:
            pass
        return True
    return False


# page (as its name and settings), how often it is prepared while people are here, how often when nobody is, in minutes
WARM_PAGES = [("map", {}, 4, 60), ("map", {"a": "HOME"}, 4, 60), ("map", {"a": "NDX"}, 6, 60), ("wire", {}, 5, 60), ("cal", {}, 20, 120), ("fed", {}, 20, 180), ("odds", {}, 15, 120), ("odds", {"a": "ECONOMY"}, 15, 120), ("odds", {"a": "MARKETS"}, 15, 120), ("ycrv", {}, 30, 180),
              ("fx", {}, 45, 240), ("eco", {}, 180, 360), ("energy", {}, 180, 360), ("cot", {}, 240, 480), ("auc", {}, 30, 240), ("tsy", {}, 240, 480), ("ipo", {}, 120, 360),
              ("divcal", {}, 120, 360), ("funds", {}, 480, 720), ("ibuy", {}, 30, 240), ("screen", {}, 480, 720), ("sqz", {}, 60, 360), ("scr", {}, 10, 120), ("comp", {}, 15, 180),
              ("corr", {}, 30, 240), ("world", {}, 20, 240)]
_WPAGE = {"busy": False, "at": {}}


def warm_pages():
    """Prepare the pages that are the same for everybody, one after the other, so the first visitor of the day does not have to wait for them."""
    if _WPAGE["busy"] or yahoo_resting(600):
        return
    busy, now, shut = quiet_for() < 900, time.time(), market_session() in ("closed", "overnight")

    def every(n_, a_, b_):
        if n_ == "map":  # 500 stocks: nothing changes while the market is shut, and without the many-at-once answer it is a big download
            return 360 if shut else a_ * (4 if now < _BQ["off"] else 1) if busy else b_
        return a_ if busy else b_
    due = [(n_, k_) for n_, k_, a_, b_ in WARM_PAGES if n_ in FUNCS and now - _WPAGE["at"].get((n_, k_.get("a", "")), 0) > 60 * every(n_, a_, b_)]
    if not due:
        return
    _WPAGE["busy"] = True

    def go():
        try:
            for n_, k_ in due:
                _WPAGE["at"][(n_, k_.get("a", ""))] = time.time()
                try:
                    FUNCS[n_]["fn"](**k_)
                except Exception as e:
                    _note_limit(e)
                    loop_log(f"prepare {n_}", e)
                time.sleep(0.5)
        finally:
            _WPAGE["busy"] = False
    threading.Thread(target=go, daemon=True).start()


# The tabs of one stock: what each one keeps, and for how long that copy is good enough to skip the work
STOCK_TABS = (("ern", ("erndates",), 86400), ("fa", ("fa3",), 86400), ("ee", ("ee",), 86400), ("hds", ("hds",), 2 * 86400), ("ins", ("ins",), 86400), ("rv", ("peers2",), 5 * 86400),
              ("gex", ("optchain3",), 3600), ("txt", ("txt",), 20 * 3600), ("diff", ("diff10k2",), 6 * 86400))
SEC_TABS = ("txt", "diff")  # whole annual reports: up to 15 seconds of reading each, so only for stocks whose news or filings somebody opens


def _tab_key(tab, t):
    return {"ern": ("erndates", t), "fa": ("fa3", t, "IS", "ANNUAL", "SEC" if has_identity() else "YAHOO"), "ee": ("ee", t), "hds": ("hds", t), "ins": ("ins", t), "rv": ("peers2", t),
            "gex": ("optchain3", t), "txt": ("txt", t), "diff": ("diff10k2", t)}[tab]


def _tab_ready(tab, t, good):
    key = _tab_key(tab, t)
    h = _peek(key)
    if h and time.time() - h[0] < good:
        return True
    try:  # kept on disk instead of in the shared folder
        return time.time() - (DATA / "cache" / (hashlib.sha1(repr(key).encode()).hexdigest() + ".json")).stat().st_mtime < good
    except OSError:
        return False


def warm_stock(t, pause=1.0, tabs=None, stop=lambda: False):
    """Prepare the slow tabs of one stock, one at a time. Skips what is there already. Returns how many it had to fetch."""
    n = 0
    for tab, _k, good in STOCK_TABS:
        if (tabs and tab not in tabs) or stop() or (yahoo_resting() and tab not in SEC_TABS):
            continue
        if _tab_ready(tab, t, good):
            continue
        try:
            FUNCS[tab]["fn"](t=t)
        except (ValueError, RuntimeError):
            pass  # no options, no earnings: nothing to prepare
        except Exception as e:
            if _note_limit(e):
                return n
            loop_log(f"prepare {t} {tab}", e)
        n += 1
        time.sleep(pause)
    return n


# Somebody opened a stock: its other tabs get ready while they read the first one. The web workers only leave a note (an empty file with the
# ticker as its name, nothing about who); the jobs process does the work, newest note first, so page loads never compete with it.
NEXT_DIR = DATA / "next"
STOCKISH = re.compile(r"[A-Z]{1,5}([.\-][A-Z]{1,2})?")  # NVDA, BRK-B, BF.B, but not BTC-USD
_NEXT = {"on": False, "done": {}}
_NEXT_LOCK = threading.Lock()


def warm_next(t, what=""):
    """what: "" for the usual tabs, "sec" for the annual report pages."""
    if not hosted() or os.environ.get("RT_WARM_TABS", "").strip().lower() == "off":
        return
    t = str(t or "").upper().strip()
    if not STOCKISH.fullmatch(t):  # stocks and funds only: indexes, futures and coins have none of these tabs
        return
    p_ = NEXT_DIR / (t + ("~" + what if what else ""))
    try:
        if time.time() - p_.stat().st_mtime < 1800:
            return
    except OSError:
        pass
    try:
        NEXT_DIR.mkdir(parents=True, exist_ok=True)
        p_.touch()
    except OSError:
        pass


def _sec_child(names, limit=240):
    """Read the annual reports of these stocks in a process of its own: at the lowest priority, so pages never feel it, and the memory a
    big report takes is given back when it ends."""
    import subprocess
    import sys
    names = [x for x in names if not all(_tab_ready(b_, x, g_) for b_, _k, g_ in STOCK_TABS if b_ in SEC_TABS)]
    if not names or not has_identity():
        return
    code = "import sys, rt_functions as F\nfor t in sys.argv[1:]:\n    F.warm_stock(t, pause=0.5, tabs=F.SEC_TABS)"
    try:
        subprocess.run(["nice", "-n", "15", sys.executable, "-c", code, *names], cwd=str(pathlib.Path(__file__).resolve().parent), timeout=limit,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        loop_log("prepare annual reports", e)


def _next_note(sec=False):
    """The newest note nobody has worked on yet (at most ten minutes old), or None. Notes of yesterday are thrown away.
    Notes about annual reports only with sec, and only when nothing else is waiting."""
    now, best = time.time(), None
    try:
        with os.scandir(NEXT_DIR) as it:
            for e in it:
                m = e.stat().st_mtime
                if now - m > 86400:
                    os.unlink(e.path)
                elif now - m < 600 and _NEXT["done"].get(e.name, 0) < m and (sec or "~" not in e.name):
                    r_ = ("~" not in e.name, m, e.name)
                    if best is None or r_ > best:
                        best = r_
    except OSError:
        return None
    return best and best[1:]


def start_next():
    """Runs in the jobs process: two helpers that look for notes twice a second."""
    if _NEXT["on"] or not hosted():
        return
    _NEXT["on"] = True

    def go(sec):  # only the second helper reads annual reports, so the other one is always free for the quick tabs
        while True:
            try:
                with _NEXT_LOCK:
                    n = _next_note(sec)
                    if n:
                        if len(_NEXT["done"]) > 5000:
                            _NEXT["done"].clear()
                        _NEXT["done"][n[1]] = n[0]
                if n:
                    t_, _x, what = n[1].partition("~")
                    if what == "sec":
                        _sec_child([t_])
                    else:
                        warm_stock(t_, pause=0.2, tabs=[x[0] for x in STOCK_TABS if x[0] not in SEC_TABS])
                    continue
            except Exception as e:
                loop_log("prepare tabs", e)
            time.sleep(0.5)
    for sec in (False, True):
        threading.Thread(target=go, args=(sec,), daemon=True).start()


_NIGHT = {"busy": False, "day": "", "try": 0.0}
NIGHT_FIRST = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "PLTR", "NFLX", "INTC", "MU", "COIN", "HOOD", "SOFI", "MSTR", "ASTS", "RKLB", "SMCI", "ORCL", "CRM", "UBER", "BA",
               "DIS", "NKE", "WMT", "COST", "JPM", "BAC", "GS", "V", "MA", "UNH", "LLY", "PFE", "XOM", "CVX", "F", "GM", "T", "VZ", "KO", "PEP", "MCD", "SBUX", "HD", "LOW", "TGT", "PYPL", "SHOP", "SNOW", "CRWD",
               "PANW", "NOW", "ADBE", "QCOM", "TXN", "ARM", "TSM", "ASML", "BABA", "RIVN", "LCID", "NIO", "GME", "AMC", "RDDT", "DKNG", "ABNB", "SPOT", "OKLO", "IONQ", "RGTI", "SPY", "QQQ", "IWM"]


def night_list(cap=220):
    """Whose tabs are prepared at night: what gets opened most, what is on active watchlists, a list of household names."""
    names = popular_tickers(120) + active_list_tickers(120) + NIGHT_FIRST
    return [x for x in dict.fromkeys(names) if STOCKISH.fullmatch(x)][:cap]


def warm_night():
    """Once a night (US stocks closed, 9 pm to 5 am Eastern): company profile, statements, estimates, earnings, owners and peers for the stocks
    people open most, slowly, one request at a time. During the day those tabs then open at once."""
    if _NIGHT["busy"] or time.time() - _NIGHT["try"] < 900 or os.environ.get("RT_WARM_NIGHT", "").strip().lower() == "off":
        return
    from zoneinfo import ZoneInfo
    now = dt.datetime.now(ZoneInfo("America/New_York"))
    if 5 <= now.hour < 21:
        return
    day = (now - dt.timedelta(hours=6)).date().isoformat()  # one night keeps one name on both sides of midnight
    mark = DATA / "night.json"
    try:
        if json.loads(mark.read_text(encoding="utf-8")).get("day") == day:
            return
    except Exception:
        pass
    if yahoo_resting():
        return
    _NIGHT["busy"], _NIGHT["try"] = True, time.time()

    def go():
        done = got = 0
        try:
            for x in night_list():
                h_ = dt.datetime.now(ZoneInfo("America/New_York")).hour
                if 5 <= h_ < 21 or yahoo_resting():
                    break
                try:
                    h = _peek(("info2", x))
                    if not h or time.time() - h[0] > 12 * 3600:
                        info(x)
                        time.sleep(1.0)
                    earnings_date(x)
                    got += warm_stock(x, pause=1.5, tabs=("ern", "fa", "ee", "hds", "ins", "rv"))
                    done += 1
                except Exception as e:
                    if _note_limit(e):
                        break
            else:
                wjson(mark, {"day": day, "stocks": done, "pages": got, "at": int(time.time())})
                first = night_list()[:60]
                for i in range(0, len(first), 10):  # their annual reports last: mostly there already, a new one comes once a year
                    if not 5 <= dt.datetime.now(ZoneInfo("America/New_York")).hour < 21:
                        _sec_child(first[i:i + 10], 900)
        finally:
            _NIGHT["busy"] = False
            loop_log("night preparation", RuntimeError(f"{done} stocks looked at, {got} pages prepared"))
    threading.Thread(target=go, daemon=True).start()


def warm():
    """Hosted site: keep the most-viewed pages in the shared cache so visitors never wait for a cold fetch.
    Runs in the jobs process; every web worker reads what it saves (see _hot_put). When nobody has been here for 15 minutes it
    slows right down, so an empty site does not keep asking Yahoo all night: the first visitor then gets the last copy and a new one behind it."""
    trading = market_session() in ("open", "pre", "post")
    every = 55 if quiet_for() < 900 else 600 if trading else 1800
    if _WARM["busy"] or time.time() - _WARM["last"] < every or yahoo_resting(600):
        return
    _WARM["busy"], _WARM["last"] = True, time.time()

    def lists():  # every regular visitor's own list: their first screen is then ready before they open the site
        if time.time() - _WARM["lists"] < (600 if trading else 3 * 3600):
            return
        _WARM["lists"] = time.time()
        names = active_list_tickers()
        for i in range(0, len(names), 40):
            closes(names[i:i + 40], "1y")

    def popular():
        if not trading:
            return
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as ex:
            list(ex.map(lambda t_: (quote(t_), daily(t_, 5)), popular_tickers(12)))

    def clean_up():
        if time.time() - _WARM["clean"] > 3600:
            _WARM["clean"] = time.time()
            hot_clean()
            hot_clean(240 * 86400, 40000, DATA / "cache")  # the lists of new share sales are used for 230 days

    def go():
        try:
            for job in (lambda: closes(WL_DEFAULT, "1y"), lambda: _today_mood(), lambda: mhub(), lambda: mkt(), lambda: quote("NQ=F"), lambda: rot(), popular, lists,
                        lambda: [(earnings_date(n_), earn_session(n_)) for n_ in BIG_EARN], lambda: breadth(),
                        lambda: [uvol(view=v_) for v_ in UVOL_VIEWS], clean_up):
                try:
                    job()
                except Exception as e:
                    loop_log("warm", e)
        finally:
            _WARM["busy"] = False
    threading.Thread(target=go, daemon=True).start()


# ---------- Discord feed: one daily post with the paper leaderboard and the ideas members liked, sent to one or more channels
# Settings (settings.txt on the VPS): DISCORD_BOT_TOKEN + DISCORD_FEED_CHANNEL (channel id), or DISCORD_FEED_WEBHOOK instead.
# Both DISCORD_FEED_CHANNEL and DISCORD_FEED_WEBHOOK take several values separated by commas, one per server.
# Optional: DISCORD_HOT_LIKES (likes an idea needs before it is broadcast, default 3).
def _feed_targets():
    hooks = [h for h in re.split(r"[,\s]+", os.environ.get("DISCORD_FEED_WEBHOOK", "").strip()) if h]
    tok = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    chans = [c for c in re.split(r"[,\s]+", os.environ.get("DISCORD_FEED_CHANNEL", "").strip()) if c] if tok else []
    return [("hook", h) for h in hooks] + [("bot", c) for c in chans]


def discord_feed_on():
    return bool(_feed_targets())


def discord_hot_likes():
    try:
        return max(1, int(os.environ.get("DISCORD_HOT_LIKES", "3") or 3))
    except ValueError:
        return 3


def site_url(q=""):
    base = os.environ.get("PUBLIC_URL", "").strip().rstrip("/") or "https://giggy-terminal.vercel.app"
    return base + ("/?q=" + requests.utils.quote(q) if q else "")


def _discord_post(kind, where, payload):
    for _ in range(2):
        if kind == "hook":
            if not re.match(r"^https://(discord\.com|discordapp\.com)/api/webhooks/\d+/[\w-]+$", where):
                raise ValueError("A DISCORD_FEED_WEBHOOK value does not look like a Discord webhook address.")
            r = requests.post(where, json=payload, timeout=20)
        else:
            if not where.isdigit():
                raise ValueError("A DISCORD_FEED_CHANNEL value is not a channel ID (numbers only).")
            r = requests.post(f"https://discord.com/api/v10/channels/{where}/messages", json=payload, timeout=20,
                              headers={"Authorization": "Bot " + os.environ.get("DISCORD_BOT_TOKEN", "").strip(), "User-Agent": "GiggysTerminal (https://giggy-terminal.vercel.app, 1.0)"})
        if r.status_code == 429:
            time.sleep(min(10.0, float((r.json() or {}).get("retry_after", 2))))
            continue
        if r.status_code >= 300:
            raise ValueError(f"Discord said {r.status_code}: {r.text[:160]}")
        return True
    raise ValueError("Discord is rate limiting right now. Try again in a minute.")


def discord_send(payload):
    """Post one message to every channel that is set up. Mentions are always switched off so a member's text can never ping anyone.
    Returns how many channels took it; raises only when none did."""
    payload = dict(payload, allowed_mentions={"parse": []})
    tg = _feed_targets()
    if not tg:
        raise ValueError("Discord feed is not set up: add DISCORD_BOT_TOKEN and DISCORD_FEED_CHANNEL (or DISCORD_FEED_WEBHOOK) to settings.txt.")
    ok, err = 0, None
    for kind, where in tg:
        try:
            _discord_post(kind, where, payload)
            ok += 1
        except Exception as e:
            err = e
            loop_log("discord channel", e)
    if not ok:
        raise err
    return ok


def discord_lb_payload(n=10, title="Paper trading leaderboard"):
    b = _paper_board_read() or {}
    rows = (b.get("rows") or [])[:n]
    if not rows:
        return None
    lines = [f"`{i + 1:>2}.` **{_dc(r['name'])}**  {r['ret']:+.1f}%  (${r['val']:,.0f})" + (f"  · biggest: {r['top']}" if r.get("top") else "") for i, r in enumerate(rows)]
    return {"embeds": [{"title": title, "url": site_url("LEADERS"), "color": 0xF5B544,
                        "description": "\n".join(lines) + f"\n\nPretend money, ranked by return. [Start trading]({site_url('PAPER')})",
                        "footer": {"text": "Paper trading only, not real money or advice. Ranked by return since start or last reset."}}]}


def discord_idea_payload(x):
    return {"embeds": [{"title": f"{x['t']} · {x.get('v', 'Idea')} idea by {x['name']}", "url": site_url(f"IDEAS {x['t']}"), "color": 0x5B8DEF,
                        "description": _dc(x["text"][:600]),
                        "fields": [{"name": "Price when posted", "value": f"${x['px']:,.2f}" if x.get("px") else "-", "inline": True},
                                   {"name": "Likes", "value": str(len(x.get("likes", []))), "inline": True}],
                        "footer": {"text": "Member idea, not advice. Like or post your own on the terminal."}}]}


def _dc(text):
    """A member's words in a Discord post: no bold, no links, no quotes of their own making."""
    return re.sub(r"([\\`*_~|>#\[\]()<:@])", r"\\\1", str(text or ""))


def _dc_likes(x):
    """Likes from accounts that are not brand new. Anybody can make three accounts in a minute."""
    return sum(1 for u_ in x.get("likes", []) if acct_age_days(u_) >= REPORT_MIN_DAYS)


def discord_liked_ideas(posted=(), limit=3, days=7):
    """Ideas worth broadcasting: enough likes, from the last week, not hidden, not from a banned member, not sent before. Most liked first."""
    hot, bn = discord_hot_likes(), banned()
    cut = (dt.datetime.now() - dt.timedelta(days=days)).isoformat()
    L = [x for x in _ideas() if x["id"] not in posted and not x.get("hidden") and x.get("u") not in bn and x["ts"] >= cut and _dc_likes(x) >= hot]
    return sorted(L, key=lambda x: (-_dc_likes(x), x["ts"]))[:limit]


def discord_daily_payload(ideas=None, friday=False):
    """The one daily post: top of the leaderboard, then any ideas that earned their likes. None when there is nothing to say."""
    rows = ((_paper_board_read() or {}).get("rows") or [])[:10 if friday else 5]
    ideas = discord_liked_ideas() if ideas is None else ideas
    if not rows and not ideas:
        return None
    parts = []
    if rows:
        parts.append("**" + ("This week's final standings" if friday else "Leaderboard") + "**\n" +
                     "\n".join(f"`{i + 1:>2}.` **{_dc(r['name'])}**  {r['ret']:+.1f}%  (${r['val']:,.0f})" for i, r in enumerate(rows)))
    if ideas:
        out = []
        for x in ideas:
            since = ""
            try:
                now = paper_price(x["t"])
                if now and x.get("px"):
                    since = f" · {(now / x['px'] - 1) * 100:+.1f}% since posted"
            except Exception:
                pass
            n = _dc_likes(x)
            text = " ".join(str(x.get("text", "")).split())
            out.append(f"**{x['t']}** {x.get('v', 'Idea')} by {_dc(x['name'])} · {n} like{'s' if n != 1 else ''}{since}\n> {_dc(text[:220])}{'...' if len(text) > 220 else ''}")
        parts.append("**Ideas members liked**\n" + "\n\n".join(out))
    parts.append(f"[Open the leaderboard]({site_url('LEADERS')}) · [Read and like ideas]({site_url('IDEAS')})")
    return {"embeds": [{"title": "Giggy's Terminal: daily update", "url": site_url(), "color": 0xF5B544, "description": "\n\n".join(parts)[:3900],
                        "footer": {"text": "Paper trading with pretend money. Member ideas are opinions, not advice."}}]}


def discord_jobs():
    """Run from the background job loop. Every trading day after the close: one post with the leaderboard and the ideas that reached the like count."""
    if not discord_feed_on():
        return
    et = et_now()
    day = et.date().isoformat()
    if not _trading_day(et.date()) or (et.hour, et.minute) < (16, 20):
        return
    with glock("discord_feed"):
        st = _gread("discord_feed.json", {})
        if st.get("daily") == day:
            return
        posted = set(st.get("ideas", []))
        ideas = discord_liked_ideas(posted)
        pl = discord_daily_payload(ideas, friday=et.weekday() == 4)
        if pl:
            discord_send(pl)
            posted.update(x["id"] for x in ideas)
            st["last_sent"] = day
        st["daily"], st["ideas"] = day, sorted(posted)[-500:]
        wjson(DATA / "discord_feed.json", st)


@fn("discord", "Owner: Discord feed status and test posts", "DISCORD · DISCORD TEST · DISCORD DAILY · DISCORD COMMANDS", ticker=False, group="Owner", hidden=True)
def discord_page(t="", a="", **kw):
    if not is_owner():
        raise ValueError("Only the site owner can use this page.")
    ar = str(a or "").upper().split()
    msg = ""
    if ar[:1] == ["TEST"]:
        n = discord_send({"content": "Test post from Giggy's Terminal. If you can read this, the feed works."})
        msg = f"Sent a test message to {n} channel{'s' if n != 1 else ''}."
    elif ar[:1] == ["COMMANDS"]:
        gs = discord_register_commands()
        msg = f"Commands registered in {len(gs)} server{'s' if len(gs) != 1 else ''}: /leaderboard, /rank, /ideas, /link. They show up right away."
    elif ar[:1] in (["DAILY"], ["LB"]):
        pl = discord_daily_payload()
        if not pl:
            raise ValueError("Nothing to post yet: nobody is on the leaderboard and no idea has enough likes.")
        n = discord_send(pl)
        msg = f"Posted today's update now to {n} channel{'s' if n != 1 else ''} (the scheduled post still happens)."
    elif ar[:1] == ["UPDOWN"]:
        import rt_updown
        n = rt_updown.post_test()
        msg = f"Posted Up or down now to {n} channel{'s' if n != 1 else ''} (the morning post still happens)."
    st = _gread("discord_feed.json", {})
    tg = _feed_targets()
    return {"title": "Discord feed", "sub": "Owner only",
            "kpis": [{"l": "Channels", "v": len(tg) or "off"}, {"l": "Command servers", "v": len(discord_guilds()) or "none"}, {"l": "Linked members", "v": len(_dlinks())}, {"l": "Last daily post", "v": st.get("last_sent", "never")},
                     {"l": "Ideas broadcast", "v": len(st.get("ideas", []))}, {"l": "Likes an idea needs", "v": discord_hot_likes()}],
            "notes": ([msg] if msg else []) + ["One post every trading day after 4:20pm New York time: the top 5 on the leaderboard (top 10 on Fridays) and up to 3 ideas that reached the like count. Ideas with fewer likes are never sent.",
                      "Set it up in settings.txt: DISCORD_BOT_TOKEN and DISCORD_FEED_CHANNEL, or DISCORD_FEED_WEBHOOK. Separate several channels or webhooks with commas. Change the like count with DISCORD_HOT_LIKES. Restart the site after changing it.",
                      "Up or down: put the channel ID in DISCORD_UPDOWN_CHANNEL and the bot posts it there with buttons at 8:30am New York time on trading days. Empty means it posts nothing. The server has to be in DISCORD_COMMAND_GUILD too, or the buttons do not answer."],
            "blocks": [], "next": ["DISCORD TEST", "DISCORD DAILY", "DISCORD UPDOWN", "DISCORD COMMANDS"], "source": "Discord API"}


# ---------- Discord commands: /leaderboard, /rank, /ideas, /link. Registered to one or more servers only (DISCORD_COMMAND_GUILD),
# answered by the site at /api/discord/interactions (set as the Interactions Endpoint URL in the Discord Developer Portal).
DISCORD_APP_ID_DEFAULT = "1584093944126509068"


def discord_app_id():
    return os.environ.get("DISCORD_APP_ID", "").strip() or DISCORD_APP_ID_DEFAULT


def discord_guilds():
    return [g for g in re.split(r"[,\s]+", os.environ.get("DISCORD_COMMAND_GUILD", "").strip()) if g.isdigit()]


DISCORD_COMMANDS = [
    {"name": "leaderboard", "description": "Top 10 paper traders on Giggy's Terminal", "type": 1},
    {"name": "rank", "description": "A paper trader's rank and return (yours if you linked your account)", "type": 1,
     "options": [{"type": 3, "name": "name", "description": "Their public name on the terminal", "required": False, "max_length": 20}]},
    {"name": "ideas", "description": "The most-liked member ideas on a stock", "type": 1,
     "options": [{"type": 3, "name": "ticker", "description": "For example NVDA", "required": True, "max_length": 12}]},
    {"name": "link", "description": "Link your Discord to your Giggy's Terminal account", "type": 1},
]


def discord_register_commands():
    tok = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    gs = discord_guilds()
    if not tok:
        raise ValueError("Add DISCORD_BOT_TOKEN to settings.txt first (Developer Portal > Bot > Reset Token), then restart.")
    if not gs:
        raise ValueError("Add DISCORD_COMMAND_GUILD to settings.txt: the ID of the server that should get the commands (several separated by commas).")
    done = []
    for g in gs:
        r = requests.put(f"https://discord.com/api/v10/applications/{discord_app_id()}/guilds/{g}/commands", json=DISCORD_COMMANDS, timeout=20,
                         headers={"Authorization": "Bot " + tok, "User-Agent": "GiggysTerminal (https://giggy-terminal.vercel.app, 1.0)"})
        if r.status_code >= 300:
            raise ValueError(f"Discord refused the commands for server {g} ({r.status_code}). Is the bot in that server with the commands permission? {r.text[:160]}")
        done.append(g)
    return done


def _dlinks():
    return _gread("discord_links.json", {})


def discord_linked_uid(did):
    return _dlinks().get(str(did))


def discord_link_code(did, dname):
    """A one-time code (10 minutes) the member types on the site to link this Discord account to their terminal account."""
    import secrets as _sec
    abc = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    code = "".join(_sec.choice(abc) for _ in range(6))
    with glock("discord_links"):
        c = _gread("discord_codes.json", {})
        now = time.time()
        c = {k: v for k, v in c.items() if v.get("exp", 0) > now and v.get("d") != str(did)}
        c[code] = {"d": str(did), "n": str(dname)[:40], "exp": now + 600}
        wjson(DATA / "discord_codes.json", c)
    return code


def _dmsg(text, ephemeral=False, embed=None):
    m = {"content": text or "", "allowed_mentions": {"parse": []}}
    if embed:
        m["embeds"] = [embed]
    if ephemeral:
        m["flags"] = 64
    return m


def discord_cmd(name, opts, did, dname):
    """Answer one slash command. Returns a message dict for Discord."""
    name = str(name or "").lower()
    if name == "leaderboard":
        pl = discord_lb_payload(10, "Paper trading leaderboard: top 10")
        return dict(pl, allowed_mentions={"parse": []}) if pl else _dmsg("Nobody is on the leaderboard yet. Start with $100,000 of pretend money: " + site_url("PAPER"))
    if name == "rank":
        rows = (_paper_board_read() or {}).get("rows") or []
        want = str(opts.get("name") or "").strip()
        if not want:
            u_ = discord_linked_uid(did)
            if not u_:
                return _dmsg("Add a name, like `/rank name:Giggy`, or use /link once so /rank shows yours.", ephemeral=True)
            want = next((n_ for n_, x in paper_names().items() if x == u_), "")
            if not want:
                return _dmsg("Your paper account is private. To show it on the leaderboard, open Paper account on the site: " + site_url("PAPER"), ephemeral=True)
        i = next((k for k, r in enumerate(rows) if r["name"].lower() == want.lower()), None)
        if i is None:
            return _dmsg(f"No one called {want[:20]} is on the leaderboard. Paper accounts are private until their owner switches it on.", ephemeral=True)
        r = rows[i]
        return _dmsg("", embed={"title": f"{r['name']}: #{i + 1} of {len(rows)}", "url": site_url("LEADERS"), "color": 0xF5B544,
                                "description": f"Return **{r['ret']:+.1f}%** · account **${r['val']:,.0f}**\n" + (f"Biggest position: {r['top']} · {r['n']} holding{'s' if r['n'] != 1 else ''} · " if r.get("top") else "")
                                + f"Trading since {r['since']}",
                                "footer": {"text": "Paper trading with pretend money, not advice."}})
    if name == "ideas":
        t_ = str(opts.get("ticker") or "").upper().strip().lstrip("$")
        if not t_ or not ok_ticker_text(t_):
            return _dmsg("That does not look like a ticker. Try `/ideas ticker:NVDA`.", ephemeral=True)
        hot, bn = discord_hot_likes(), banned()
        L = [x for x in _ideas() if x["t"] == t_ and not x.get("hidden") and x.get("u") not in bn and _dc_likes(x) >= hot]
        L = sorted(L, key=lambda x: (-_dc_likes(x), x["ts"]))[:3]
        if not L:
            return _dmsg(f"No idea on {t_} has {hot}+ likes yet. Read or post one: {site_url('IDEAS ' + t_)}")
        try:
            now = paper_price(t_)
        except Exception:
            now = None
        out = []
        for x in L:
            n = _dc_likes(x)
            since = f" · {(now / x['px'] - 1) * 100:+.1f}% since posted" if now and x.get("px") else ""
            text = " ".join(str(x.get("text", "")).split())
            out.append(f"**{x.get('v', 'Idea')}** by {_dc(x['name'])} · {n} like{'s' if n != 1 else ''} · {x['ts'][:10]}{since}\n> {_dc(text[:300])}{'...' if len(text) > 300 else ''}")
        return _dmsg("", embed={"title": f"Most-liked ideas on {t_}", "url": site_url("IDEAS " + t_), "color": 0x5B8DEF, "description": "\n\n".join(out)[:3900],
                                "footer": {"text": "Member ideas are opinions, not advice."}})
    if name == "link":
        u_ = discord_linked_uid(did)
        if u_:
            return _dmsg("Your Discord is already linked. To unlink it, open the Link page on the site: " + site_url("LINK"), ephemeral=True)
        code = discord_link_code(did, dname)
        return _dmsg(f"Your code is **{code}** (works for 10 minutes, once).\nSign in at {site_url('LINK')} and type the code there. "
                     "Only you can see this message.", ephemeral=True)
    return _dmsg("I do not know that command.", ephemeral=True)


@fn("link", "Link your Discord account so the bot knows which trader you are", "LINK · LINK CODE · LINK OFF", ticker=False, group="Community", hidden=True)
def link_page(t="", a="", **kw):
    if hosted() and not uid():
        raise ValueError("Sign in first, then link your Discord.")
    me = uid() or "local"
    ar = args(a)
    msg = ""
    if ar[:1] == ["OFF"]:
        with glock("discord_links"):
            L = _dlinks()
            L = {k: v for k, v in L.items() if v != me}
            wjson(DATA / "discord_links.json", L)
        msg = "Unlinked. The bot no longer knows this account."
    elif ar:
        code = ar[0].strip()[:12]
        with glock("discord_links"):
            c = _gread("discord_codes.json", {})
            hit = c.pop(code, None)
            if not hit or hit.get("exp", 0) < time.time():
                raise ValueError("That code did not work. Codes last 10 minutes and work once: type /link in Discord for a new one.")
            L = {k: v for k, v in _dlinks().items() if v != me}
            L[hit["d"]] = me
            wjson(DATA / "discord_links.json", L)
            wjson(DATA / "discord_codes.json", c)
        msg = f"Linked to Discord account {hit.get('n') or ''}. /rank in Discord now shows you."
        try:
            import rt_updown
            rt_updown.merge(hit["d"], me)
        except Exception as e:
            loop_log("up or down after linking", e)
    linked = any(v == me for v in _dlinks().values())
    blocks = [form("LINK {code}", [("code", "Code from /link in Discord", "")], "Link", "")] if not linked else []
    return {"title": "LINK", "sub": "your Discord account",
            "kpis": [{"l": "Discord", "v": "linked" if linked else "not linked"}],
            "notes": ([msg] if msg else []) + (["Linked. Type LINK OFF to unlink."] if linked else
                      ["In a server with Giggy's Terminal bot, type /link. The bot replies with a code only you can see. Type it here."]),
            "blocks": blocks, "next": ["LINK OFF"] if linked else ["LEADERS", "IDEAS"], "source": "Discord"}


def check_alerts_once():
    """One round of the background work, about once a minute. It only starts things: each runs in a lane of its own (bg_job), so a source that hangs or
    a hundred morning digests never keep a price alert waiting."""
    bg_job("price alerts", price_alerts, 50)
    if os.environ.get("RT_MODE", "").strip().lower() == "hosted":
        for f in (start_next, warm, warm_pages, store_maybe_run, warm_night, ins_maybe_run, research_jobs, tell_owner):
            try:
                f()
            except Exception as e:
                loop_log(f.__name__, e)
    bg_job("paper jobs", _paper_lane, 50)
    bg_job("discord feed", discord_jobs, 50)
    bg_job("map values", heat_jobs, 50)
    for name_, job in list(JOBS):
        bg_job(name_, job, 50)
    if has_identity():
        bg_job("filing alerts", lambda: _for_members("filing_alerts.json", check_filing_alerts_user), 600)
    bg_job("digests", lambda: _for_members("digest.json", check_digest_user), 50)


def _members_with(name):
    """Everybody who has that file, None for the one person of a personal install."""
    ud = DATA / "users"
    return ([None] if (DATA / name).exists() else []) + ([p_.name for p_ in ud.iterdir() if (p_ / name).exists()] if ud.exists() else [])


def _for_members(name, f):
    for u in _members_with(name):
        tok = S.USER.set(u)
        try:
            f()
        except Exception as e:
            loop_log(f"{name.split('.')[0]} user={u or 'local'}", e)
        finally:
            S.USER.reset(tok)


def many_prices(tickers, most=40):
    """The last price of many tickers: all in one request, the few that did not come one by one, for at most that many seconds. Leaves out what did not come."""
    ts = [t_ for t_ in dict.fromkeys(tickers) if t_]
    out = {t_: q[0] for t_, q in yahoo_quotes(ts).items() if t_ in set(ts)} if ts else {}
    left = [t_ for t_ in ts if t_ not in out]
    if left and not source_down():
        import contextvars
        until, _MANY["turn"] = time.time() + most, _MANY.get("turn", 0) + 1
        k = _MANY["turn"] * 7 % len(left)  # start somewhere else each time, so nobody is always last in line
        todo, got = left[k:] + left[:k], {}

        def work():
            while todo and time.time() < until:
                try:
                    t_ = todo.pop(0)
                    got[t_] = cached(("lastpx", t_), 30, lambda: last_price(t_))
                except Exception:
                    pass
        th = [threading.Thread(target=contextvars.copy_context().run, args=(work,), daemon=True) for _ in range(6)]
        for x in th:
            x.start()
        for x in th:
            x.join(max(0, until + 2 - time.time()))
        out.update(dict(got))
    now = time.time()
    for t_, v in out.items():
        _mem_put(("lastpx", t_), (now, v))  # practice orders look here first
    return out


_MANY = {}


def _paper_lane():
    """The practice accounts. All prices they need come first, in one request."""
    if source_down():
        return
    need = set()
    if market_open():
        for u in _members_with("paper.json"):
            p = _f13_json_path(paper_file(u) if u else DATA / "paper.json") or {}
            if p.get("orders"):
                need |= {o["t"] for o in p["orders"]} | set(p.get("pos", {}))
    if need:
        many_prices(need)
    paper_jobs()


def price_alerts():
    watch = {}
    for u in _members_with("alerts.json"):
        tok = S.USER.set(u)
        try:
            L = {al["ticker"] for al in load_alerts() if al.get("active")}
            if L:
                watch[u] = L
        except Exception as e:
            loop_log(f"alerts user={u or 'local'}", e)
        finally:
            S.USER.reset(tok)
    px = many_prices(sorted(set().union(*watch.values()))) if watch else {}
    lost = 0
    for u, L in watch.items():
        if not any(t_ in px for t_ in L):
            continue
        if lost >= 3:  # the push service does not take anything: the others are looked at in the next round, not after twenty seconds each
            break
        tok = S.USER.set(u)
        try:
            lost += _check_alerts_user(px)
        except Exception as e:
            loop_log(f"alerts user={u or 'local'}", e)
        finally:
            S.USER.reset(tok)


ALRT_LATE = {"=F": " Futures prices here are 10 to 15 minutes late."}


_SENT = set()  # alerts that went out but could not be written down as done (a full disk): never twice


def _check_alerts_user(px=None):
    """Compare one member's alerts with these prices and send what was reached. Returns how many pushes the push service did not take."""
    lost = 0
    if px is None:
        px = many_prices({al["ticker"] for al in load_alerts() if al.get("active")})
    with ulock():
        alerts, hits, now = load_alerts(), [], dt.datetime.now().isoformat(timespec="seconds")
        for al in alerts:
            if not al.get("active") or al["ticker"] not in px:
                continue
            p = px[al["ticker"]]
            al["last"], al["checked"] = p, now
            if (p >= al["level"]) if al["op"] == "above" else (p <= al["level"]):
                al["active"], al["triggered"] = False, now
                al.pop("error", None)
                hits.append(al)
        try:
            save_alerts(alerts)  # written down as done before anything is sent
        except OSError as e:
            loop_log("saving alerts", e)
        again = False
        for al in hits:
            k = (uid(), al["ticker"], al["op"], al["level"], al.get("created"))
            if k in _SENT:
                continue
            if len(_SENT) > 5000:
                _SENT.clear()
            _SENT.add(k)
            try:
                notify(f"{al['ticker']} {al['op']} {al['level']:g}", f"{al['ticker']} is at {al['last']:.2f}, {al['op']} your level {al['level']:g}." + ALRT_LATE.get(al["ticker"][-2:], ""),
                       page=f"{al['ticker']} GP", mark=f"{al['ticker']} {al['op']} {al['level']:g}")
                al.pop("error", None)
            except NoDevice:  # reached, but there is nobody to tell: the Alerts page says so, and it is not tried again
                al["error"], again = "no device", True
            except Exception as e:  # not sent: it stays on and is tried again
                _SENT.discard(k)
                al["active"], al["error"], again = True, str(e)[:120], True
                al.pop("triggered", None)
                lost += not isinstance(e, ValueError)  # a ValueError is about this one person, like a daily limit
                loop_log("price alert push", e)
        if again:
            save_alerts(alerts)
    return lost


# ---------- is the background process alive, and what does the owner hear about
BEAT = DATA / "jobs.beat"
JOBS_HANG = int(os.environ.get("RT_JOBS_HANG", "").strip() or 600)  # seconds without a sign of life
LANE_MOST, LANE_ALERTS = 3 * 3600, 1200  # a lane that is busy for longer than this (seconds) hangs, the one for price alerts much sooner


def beat():
    """Written after every round: this process works, and how long its lanes are busy."""
    now = time.time()
    try:
        wjson(BEAT, {"at": now, "pid": os.getpid(), "busy": {n_: int(now - st["last"]) for n_, st in list(_BG.items()) if st["busy"]}})
    except OSError:
        try:
            os.utime(BEAT)  # a full disk is no reason to take it for dead
        except OSError:
            pass


def beat_read():
    """The last sign of life of the background process: seconds ago, its number, its busy lanes."""
    d = _gread("jobs.beat", {})
    try:
        d["age"] = time.time() - BEAT.stat().st_mtime
    except OSError:
        d["age"] = None
    return d


def jobs_stuck():
    """Why the background process has to be replaced, or ""."""
    d = beat_read()
    if d["age"] is None:
        return ""
    if d["age"] > JOBS_HANG:
        return f"no sign of life for {d['age'] / 60:.0f} minutes"
    slow = next(((n_, sec) for n_, sec in (d.get("busy") or {}).items() if sec > (LANE_ALERTS if n_ == "price alerts" else LANE_MOST)), None)
    return f"{slow[0]} busy for {slow[1] // 60} minutes" if slow else ""


def jobs_kill(why):
    """Stop a background process that hangs, also one whose own web worker is gone, and tell the owner. True when there was one."""
    import signal
    pid = int(num(beat_read().get("pid")) or 0)
    try:
        if pid <= 1 or b"jobs.py" not in pathlib.Path(f"/proc/{pid}/cmdline").read_bytes():
            return False
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return False
    try:
        os.utime(BEAT)  # the next one gets its own ten minutes
    except OSError:
        pass
    loop_log("jobs", RuntimeError(f"background process {pid} stopped and started again: {why}"))
    owner_push("Background process started again", f"It hung ({why}). Alerts work again.")
    return True


def tell_owner():
    """Push to the owner when a source is down for a quarter of an hour, or when the disk gets full. Once for each."""
    told, now = _TOLD, time.time()
    for name in ("Yahoo Finance", "The SEC"):
        t0 = source_down(name)
        if t0 and now - t0 > 900 and told.get(name) != t0:
            told[name] = t0
            owner_push(f"{name} is not answering", f"{down_words('sheet' if name[0] == 'Y' else 'cf')} Members see older numbers with their date. Look at STATS.")
    free = disk_free()
    if free is not None and free < 2 and now - told.get("disk", 0) > 86400:
        told["disk"] = now
        owner_push("The disk is nearly full", f"{free:.1f} GB left on the server. Nothing can be saved when it is full.")


_TOLD = {}


def disk_free():
    import shutil
    try:
        return shutil.disk_usage(DATA).free / 1e9
    except OSError:
        return None


@fn("alrt", "Price alerts to your phone or computer", "AAPL ALRT 300 · ALRT · ALRT TEST · ALRT DEL 1 · ALRT CLEAR", ticker=False, group="Portfolio")
def alrt(t="", a="", **kw):
    ar = args(a)
    msg = []
    t = (t or "").upper().strip()
    if ar and ar[0] == "TEST":
        ntfy_test_ok()
        _ntfy("Research terminal", "Test alert. Price levels will arrive like this.", "white_check_mark")
        tp = ntfy_topic()
        msg.append(f"Test sent to your private channel {tp}. Nothing on your phone? Install the free ntfy app, tap +, and subscribe to {tp} exactly. "
                   "Every account has its own channel, so an older subscription will not get these.")
    elif ar and ar[0] == "DEL" and len(ar) > 1:
        with ulock():
            al = load_alerts()
            i = int(num(ar[1]) or 0)
            if 1 <= i <= len(al):
                al.pop(i - 1)
                save_alerts(al)
    elif ar and ar[0] == "CLEAR":
        with ulock():
            save_alerts([x for x in load_alerts() if x.get("active")])
    elif t and ar:
        lv, op = ar[0], ""
        if lv[0] in "<>":
            op, lv = ("above" if lv[0] == ">" else "below"), lv[1:]
        elif len(ar) > 1 and ar[1] in ("ABOVE", "BELOW"):
            op = ar[1].lower()
        level = num(lv)
        if level is None:
            raise ValueError("Usage: AAPL ALRT 300   or   AAPL ALRT <280")
        p = last_price(t)
        op = op or ("above" if level >= p else "below")
        with ulock():
            al = load_alerts()
            if sum(1 for x in al if x.get("active")) >= 25:
                raise ValueError("You can watch up to 25 price levels. Remove one first.")
            al.append({"ticker": t, "op": op, "level": level, "active": True, "last": p, "created": dt.datetime.now().isoformat(timespec="seconds")})
            save_alerts(al)
        msg.append(f"Watching {t} for a move {op} {level:g} (now {p:.2f})." + ALRT_LATE.get(t[-2:], ""))
    lv = lambda v: f"{v:,.2f}" if abs(v) >= 1 else f"{v:g}"
    rows = [{"ticker": x["ticker"], "op": f"{x['op']} {lv(x['level'])}", "last": x.get("last"), "dist": f"{abs(x['level'] / x['last'] - 1) * 100:.1f}% away" if x.get("last") and x.get("active") else "",
             "status": alrt_state(x), "del": f"remove|ALRT DEL {i + 1}"} for i, x in enumerate(load_alerts())]
    return {"title": "ALRT", "sub": "price alerts", "notes": msg, "next": ["ALRT CLEAR"] if any(not x["active"] for x in load_alerts() if "active" in x) else [],
            "blocks": [form("{ticker} ALRT {level}", [("ticker", "Ticker", t), ("level", "Alert me when the price crosses", "")], "Add alert"), table(rows, [("ticker", "Ticker", "cmd"), ("op", "Tell me when it is", "text"), ("last", "Price", "num2"), ("dist", "Still to go", "text"),
                                    ("status", "Status", "text"), ("del", "", "cmdbtn")]) if rows else {"type": "text", "text": "No alerts yet."}],
            "source": "Checked every 60 seconds while the terminal is running."}


def alrt_state(x):
    """What an alert is doing, in words."""
    if x.get("active"):
        return "watching" + (", the last try to send it failed" if x.get("error") else "")
    try:
        d = dt.datetime.fromisoformat(str(x.get("triggered", "")))
        when = f"reached {d:%b} {d.day}, {(d.hour - 1) % 12 + 1}:{d:%M} {'am' if d.hour < 12 else 'pm'}"
    except ValueError:
        when = "reached"
    return when + (", not sent: no device was set up" if x.get("error") == "no device" else "")


def _hour_on(hhmm, by):
    """The digest is kept in Central time, the pages speak New York time."""
    hh, mm = (int(x) for x in str(hhmm).split(":"))
    return f"{(hh + by) % 24:02d}:{mm:02d}"


_alrt_price = alrt  # the price-alert panel above is reused: the function below wraps it and adds filing alerts


@fn("alrt", "Alerts on your phone or computer: price levels, new SEC filings and a morning digest", "AAPL ALRT 300 · AAPL ALRT FILINGS · ALRT · ALRT DEL 1 · ALRT FDEL AAPL", ticker=False, group="Portfolio")
def alrt_all(t="", a="", **kw):
    ar = args(a)
    tk = (t or "").upper().strip()
    extra = []
    if ar and ar[0] == "FILINGS":
        tk = tk or (ar[1] if len(ar) > 1 else "")
        if not tk:
            raise ValueError("Usage: AAPL ALRT FILINGS")
        if not has_identity():
            raise ValueError("Filing alerts need SEC data, which is not switched on yet.")
        cik = cik_of(tk)
        if not cik:
            raise ValueError(f"{tk} was not found among SEC-registered tickers.")
        fl = sec_recent(cik)
        with S.LOCK:
            d = falerts_load()
            if tk not in d and len(d) >= 20:
                raise ValueError("You can watch up to 20 companies for filings.")
            d[tk] = {"cik": cik, "last": fl[0]["acc"] if fl else "", "added": dt.date.today().isoformat()}
            falerts_save(d)
        extra.append(f"You will get a phone alert when {tk} files with the SEC.")
        t, a = "", ""
    elif ar and ar[0] == "FDEL" and len(ar) > 1:
        with S.LOCK:
            d = falerts_load()
            d.pop(ar[1], None)
            falerts_save(d)
        t, a = "", ""
    elif ar and ar[0] == "NTFY":
        f_ = udir() / "ntfy_on"
        if ar[1:] == ["OFF"]:
            f_.unlink(missing_ok=True)
            extra.append("Alerts do not go to the ntfy app any more.")
        elif ar[1:] == ["ON"]:
            f_.write_text("", encoding="utf-8")
            extra.append("Alerts go to the ntfy app when no device of yours takes them. Follow the two steps on this page.")
        t, a = "", ""
    elif ar and ar[0] == "DIGEST":
        dg = digest_load()
        sub_ = ar[1] if len(ar) > 1 else "ON"
        if sub_ == "OFF":
            dg["on"] = False
            extra.append("Morning digest is off.")
        elif sub_ == "TEST":
            if not devices_on():
                ntfy_test_ok()
            elif hosted() and not a_day("digest_test", 5):
                raise ValueError("You have sent yourself five digests today. The next try is possible tomorrow.")
            title, body = build_digest()
            notify(title, body, "sunrise", "PREP", "digest")
            extra.append("Sent a digest just now. If nothing arrived, look at the top of this page.")
        else:
            said = ar[2] if sub_ == "ON" and len(ar) > 2 else sub_ if ":" in sub_ else ""
            try:
                hh, mm = (int(x) for x in (_hour_on(said, -1) if said else dg.get("time", "07:30")).split(":"))
                assert 0 <= hh <= 20 and 0 <= mm <= 59
            except Exception:
                raise ValueError("Give the time as HH:MM in New York time, for example ALRT DIGEST ON 08:30")
            dg.update({"on": True, "time": f"{hh:02d}:{mm:02d}"})
            n_ = now_ct()
            if (n_.hour, n_.minute) > (hh, mm):
                dg["last"] = n_.date().isoformat()  # already past today's time: start tomorrow
            extra.append(f"Morning digest is on: weekdays at {_hour_on(dg['time'], 1)} New York time (your futures, your movers, earnings today, the Fed and new filings).")
        digest_save(dg)
        t, a = "", ""
    out = _alrt_price(t, a, **kw)
    d = falerts_load()
    rows = [{"t": k_, "since": v.get("added", ""), "del": f"remove|ALRT FDEL {k_}"} for k_, v in sorted(d.items())]
    out["title"], out["sub"] = "ALRT", "alerts"
    out["notes"] = extra + out.get("notes", [])
    import rt_push
    way = {"on": ntfy_on(), "topic": ntfy_topic() if ntfy_on() else ""}
    out["blocks"] = [{"type": "x", "x": "push", **rt_push.state(), "ntfy": way},
                     {"type": "text", "title": "Price alerts", "text": "Get a message when a price crosses your level. Stocks and funds: from 9:30 to 4:00 New York only. Futures prices are 10 to 15 minutes late. "
                                                                         "We look once a minute, so a quick touch in between can be missed."}] + out.get("blocks", []) + [
        {"type": "text", "title": "Filing alerts", "text": "Get a message when a company files something new with the SEC: earnings, announcements, insider trades, offerings."},
        form("{ticker} ALRT FILINGS", [("ticker", "Ticker", tk if ar and ar[0] == "FILINGS" else "")], "Watch filings"),
        table(rows, [("t", "Ticker", "cmd"), ("since", "Watching since", "date"), ("del", "", "cmdbtn")]) if rows else {"type": "text", "text": "No filing alerts yet."}]
    dg = digest_load()
    on = bool(dg.get("on"))
    out["blocks"] += [
        {"type": "text", "title": "Morning digest", "text": (f"On: weekdays at {_hour_on(dg.get('time', '07:30'), 1)} New York time. " if on else "Off. ") +
         "One message before the open with futures, your biggest movers, your stocks reporting earnings today, a Fed decision if there is one, and new SEC filings from companies you follow."},
        form("ALRT DIGEST ON {time}", [("time", "Send time, New York (HH:MM)", _hour_on(dg.get("time", "07:30"), 1))], "Turn on" if not on else "Change time")]
    out["next"] = [n_ for n_ in out.get("next", [])] + (["ALRT DIGEST TEST", "ALRT DIGEST OFF"] if on else ["ALRT DIGEST TEST"])
    out["source"] = "Prices checked every minute, filings every 10 minutes, the digest once each weekday morning, while the terminal is running."
    return out


# ------------------------------------------------------------------ pages that live in their own file
# Each file registers its pages with @F.fn like the ones above and may add to FAST_OK, WARM_PAGES and JOBS.
# They are loaded last, so everything in this file is there for them.
MORE_FILES = ("rt_push", "rt_plan", "rt_reach", "rt_habits", "rt_option", "rt_prep", "rt_setups", "rt_ai", "rt_journal", "rt_check", "rt_keep", "rt_week", "rt_updown")


def _load_more():
    import sys, importlib
    sys.modules.setdefault("rt_functions", sys.modules[__name__])
    for name_ in MORE_FILES:
        try:
            if name_ in sys.modules:
                importlib.reload(sys.modules[name_])  # the owner's reload button starts this file over, so theirs too
            else:
                importlib.import_module(name_)
        except Exception as e:  # one broken file never takes the site down
            loop_log("loading " + name_, e)


_load_more()
