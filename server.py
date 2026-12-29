"""Research terminal: thin web server. All functions live in rt_functions.py (hot reloadable).
Personal install: run start_terminal.bat, then open http://127.0.0.1:8765
Hosted for many users: set RT_MODE=hosted in settings.txt (see HOSTING.md). Each signed-in user gets their own data folder.
"""
import os, time
os.environ["TZ"] = "America/New_York"  # the market's clock: "today" and every saved time mean New York
if hasattr(time, "tzset"):  # not on Windows
    time.tzset()
import asyncio, contextlib, importlib, threading, time, math, datetime as dt, pathlib, traceback
import os, re, gzip, json, hmac, hashlib, base64, secrets, collections
from urllib.parse import urlencode
os.umask(0o077)  # what this program writes is for its own user only: accounts, sign-in key, members' folders
import pandas as pd
import requests
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

import rt_config
import rt_state as S
import rt_functions as F

ROOT = pathlib.Path(__file__).resolve().parent
rt_config.load_env()
app = FastAPI(title="Research Terminal", docs_url=None, redoc_url=None, openapi_url=None)

# ------------------------------------------------------------------ hosted mode: sign-in, sessions, per-user limits
HOSTED = os.environ.get("RT_MODE", "").strip().lower() == "hosted"
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
DEV_LOGIN = os.environ.get("RT_DEV_LOGIN", "").strip() == "1"
LOGIN_MODE = os.environ.get("RT_LOGIN", "").strip().lower() or "open"  # open (no sign-in) | local (username + password, stored here) | supabase | discord
OPEN_LOGIN = LOGIN_MODE not in ("discord", "supabase", "local")
SUPA_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPA_KEY = os.environ.get("SUPABASE_KEY", "").strip()  # the publishable (anon) key, safe to show in a browser
ADMINS = {x.strip() for x in os.environ.get("RT_ADMIN", "").split(",") if x.strip()}
RATE = int(os.environ.get("RT_RATE_PER_MIN", "150") or 150)
COOKIE, MAX_AGE = "rt_s", 30 * 86400
HITS = collections.defaultdict(collections.deque)


def _origin(u):
    """https://name[:port] written the way browsers write it in the Origin header, or "" if it is anything else.
    Plain http only on this computer, for tests: anywhere else a pass could be read on its way."""
    m = re.fullmatch(r"(https://[a-z0-9][a-z0-9.-]*|http://(?:127\.0\.0\.1|localhost))(:\d{1,5})?/?", u.strip().lower())
    return "" if not m else m[1] + ("" if (m[1][:5], m[2]) in (("https", ":443"), ("http:", ":80")) else m[2] or "")


# The direct way: people open PUBLIC_URL (Vercel, which counts every request), and their page fetches its data straight from this server's own
# address, DIRECT_URL. Empty or not usable: everything goes through PUBLIC_URL, as before. SITE is the only website that may use it.
SITE, DIRECT = _origin(PUBLIC_URL), _origin(os.environ.get("DIRECT_URL", ""))
if not (HOSTED and SITE) or SITE == DIRECT:
    DIRECT = ""


def _key():
    f = ROOT / "data" / "session.key"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(secrets.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip().encode()


def _signed(d, key):
    body = base64.urlsafe_b64encode(json.dumps(d).encode()).decode()
    return body + "." + hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def make_session(uid, name, v=0):
    return _signed({"u": uid, "n": name[:40], "e": int(time.time()) + MAX_AGE, "v": v}, _key())


def read_session(request):
    return _read_signed(request.cookies.get(COOKIE, ""), _key())


def _read_signed(raw, key):
    """Who a cookie or a pass belongs to, or None. Both are checked here, so whatever ends the one ends the other at the same moment."""
    body, _, sig = raw.rpartition(".")
    try:
        if not body or not hmac.compare_digest(sig, hmac.new(key, body.encode(), hashlib.sha256).hexdigest()):
            return None
        d = json.loads(base64.urlsafe_b64decode(body.encode()))
        if d["e"] < time.time() or not re.fullmatch(r"[a-z0-9]{2,40}", d["u"]):
            return None
        if LOGIN_MODE == "local" and not d["u"].startswith("u"):
            return None  # cookie from another sign-in mode
        if LOGIN_MODE == "local":
            sv = _sess_versions().get(d["u"])
            if sv is None or int(d.get("v", 0)) != sv:  # account deleted, or password changed since this cookie was made
                return None
        return d
    except Exception:
        return None


# The pass for the direct way. It is signed with a key of its own, made from ours for this one purpose, so a pass is never a cookie and a cookie never a pass.
PASS_AGE = 12 * 3600


def _pass_key():
    return hmac.new(_key(), b"pass for the direct way", hashlib.sha256).digest()


def make_pass(sess):
    """What the page needs to come the direct way: the address, the pass, and how many seconds it lasts. Never longer than the sign-in it is made from."""
    now = int(time.time())
    left = min(PASS_AGE, int(sess["e"]) - now)
    if left < 600:
        return None  # the sign-in is about to end: not worth it
    return {"u": DIRECT, "k": _signed({"k": "pass", "u": sess["u"], "v": sess.get("v", 0), "e": now + left}, _pass_key()), "e": left}


def read_pass(raw):
    d = _read_signed(raw, _pass_key())
    return d if d and d.get("k") == "pass" else None


def allow(uid, limit=None, window=60):
    q, now = HITS[uid], time.time()
    if len(HITS) > 20000:
        for k_ in [k for k, v in HITS.items() if not v or now - v[-1] > 3600]:
            HITS.pop(k_, None)
        q = HITS[uid]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= (limit or RATE):
        return False
    q.append(now)
    return True


# How much one person may have running at the same time in this worker. What comes on top waits outside the threads, so it holds up nobody else.
# Measured in the browser: the first visit and a desk with six panels run four at once, a stock two. A second tab on top only queues for a moment.
AT_ONCE, IN_LINE = int(os.environ.get("RT_AT_ONCE", "").strip() or 6), 60
LANES = {}


@contextlib.asynccontextmanager
async def _lane(uid):
    """Gives False when that person's line is too long. Used on the event loop only, so it needs no lock."""
    lane = LANES.setdefault(uid, [asyncio.Semaphore(AT_ONCE), 0])
    if lane[1] >= AT_ONCE + IN_LINE:
        yield False
        return
    lane[1] += 1
    try:
        async with lane[0]:
            yield True
    finally:
        lane[1] -= 1
        if not lane[1]:
            LANES.pop(uid, None)


def _too_fast(sess, ip):
    return not allow(sess["u"]) or (OPEN_LOGIN and not allow("ip:" + ip[:60], RATE * 3))


def signed_in(uid, name, v=0, device=""):
    d = ROOT / "data" / "users" / uid
    d.mkdir(parents=True, exist_ok=True)
    f = d / "profile.json"
    prof = {}
    try:
        prof = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        pass
    prof.setdefault("first_seen", dt.datetime.now().isoformat(timespec="seconds"))
    prof.update({"name": name, "last_login": dt.datetime.now().isoformat(timespec="seconds")})
    try:
        F.wjson(f, prof)
    except OSError as e:  # a full disk is no reason to keep somebody out
        F.loop_log("profile", e)
    r = RedirectResponse("/", status_code=303)
    if device:
        r.set_cookie(DEVICE, device, max_age=365 * 86400, path="/auth/", httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    r.set_cookie(COOKIE, make_session(uid, name, v), max_age=MAX_AGE, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    return r


OPEN_PATHS = ("/login", "/auth/", "/manifest.json", "/icon-", "/apple-touch-icon", "/favicon", "/d2.js", "/d2.css", "/x/", "/inter.woff2", "/sw.js", "/api/discord/interactions", "/embed/x")


def _body_limit(path):
    return 4_000_000 if path == "/api/share/discord" else 3_000_000 if path == "/api/fn/journal" else 64_000  # broker files are long


def _too_long(request, path):
    try:
        return int(request.headers.get("content-length") or 0) > _body_limit(path)
    except ValueError:
        return False


# What a page of this site may load, and from where. Everything else is refused by the browser, also when something slipped into a page. RT_CSP=off turns it off.
CSP = "" if not HOSTED or os.environ.get("RT_CSP", "").strip().lower() == "off" else "; ".join((
    "default-src 'self'", "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net", "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:", "font-src 'self' data:",
    f"connect-src 'self' {DIRECT} {_origin(SUPA_URL)}".rstrip(), f"frame-src 'self' https://embed.polymarket.com {DIRECT}".rstrip(),
    "object-src 'none'", "base-uri 'none'", "form-action 'self'", "frame-ancestors 'self'"))


def _guard(resp, path=""):
    if path.startswith(("/api/", "/auth/")):
        resp.headers.setdefault("Cache-Control", "no-store")
    if CSP and resp.headers.get("content-type", "").startswith("text/html"):
        resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if not path.startswith("/embed/"):  # made to be shown on the site while it lives at the server's own address. Its policy says by whom
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    return resp


TOO_LONG, SIGN_IN = {"error": "That is too much text to send at once."}, {"error": "Please sign in again.", "login": True}
SLOW_DOWN = {"error": "ValueError: Slow down a little. Too many requests in the last minute, try again shortly."}


ONLY_US = {"error": "This only works from the site itself. Reload the page and try again."}


def _from_elsewhere(request, path):
    """Sent by a form or script on another website? Our own page always sends JSON, which other sites cannot do without asking first."""
    return path != "/api/discord/interactions" and request.method == "POST" and (
        not request.headers.get("content-type", "").lower().startswith("application/json") or request.headers.get("sec-fetch-site", "").lower() == "cross-site")


def _is_direct(request, path):
    """Did this come the direct way? Our own page asks with plain text there (browsers then skip the extra OPTIONS request) and with JSON on the usual way."""
    return bool(DIRECT) and path.startswith("/api/fn/") and (
        request.method == "OPTIONS" or (request.method == "POST" and request.headers.get("content-type", "").lower().startswith("text/plain")))


async def direct_gate(request, call_next, path):
    """The door for the direct way. Only our own website gets past it (browsers write the Origin line themselves, a page cannot change it).
    Cookies are not looked at. Who is asking comes from the pass in the body, and fn() checks that before any page runs."""
    if request.headers.get("origin", "") != SITE:
        return _guard(JSONResponse({"error": "This address only answers its own website."}, status_code=403, headers={"Vary": "Origin"}))
    if request.method == "OPTIONS":
        resp = Response(status_code=204, headers={"Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400"})
    elif _too_long(request, path):
        resp = JSONResponse(TOO_LONG, status_code=413)
    else:
        request.state.user, request.state.direct = None, True
        resp = await call_next(request)
    resp.headers["Access-Control-Allow-Origin"] = SITE
    resp.headers.add_vary_header("Origin")
    return _guard(resp)


@app.middleware("http")
async def gate(request: Request, call_next):
    if not HOSTED:
        return await call_next(request)
    path = request.scope["path"]  # the one the routes go by. request.url also has the Host line in it, and a visitor can write anything there
    if _is_direct(request, path):
        return await direct_gate(request, call_next, path)
    if request.method == "POST" and _too_long(request, path):
        return JSONResponse(TOO_LONG, status_code=413)
    if _from_elsewhere(request, path):
        return _guard(JSONResponse(ONLY_US, status_code=415))
    sess = read_session(request)
    fresh = None
    if sess is None and OPEN_LOGIN and request.method == "GET" and not path.startswith("/api/") and not path.startswith(OPEN_PATHS):
        fresh = "a" + secrets.token_hex(12)
        sess = {"u": fresh, "n": ""}
    request.state.user = sess
    request.state.fresh = bool(fresh)
    if sess is None and not path.startswith(OPEN_PATHS):
        if path.startswith("/api/"):
            return JSONResponse(SIGN_IN, status_code=401)
        return RedirectResponse("/login", status_code=303)
    if sess and path.startswith("/api/fn/"):
        if request.method != "POST" and not path.endswith("/_help"):
            return JSONResponse({"error": "Use POST."}, status_code=405)
        if _too_fast(sess, _client_ip(request)):
            return JSONResponse(SLOW_DOWN)
    elif sess and path.startswith(("/api/prefs", "/api/boot", "/api/export", "/auth/account")) and not allow("x:" + sess["u"], 40):
        return JSONResponse({"error": "Slow down a little and try again in a minute."}, status_code=429)
    resp = _guard(await call_next(request), path)
    if fresh:
        resp.set_cookie(COOKIE, make_session(fresh, ""), max_age=MAX_AGE, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    return resp


class CountBody:
    """The size limit for senders who do not say how much is coming: count it on its way in and hang up when it is too much."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        left = _body_limit(scope["path"])

        async def counted():
            nonlocal left
            m = await receive() if left >= 0 else {"type": "http.disconnect"}
            left -= len(m.get("body") or b"")
            return m if left >= 0 else {"type": "http.disconnect"}
        await self.app(scope, counted, send)


app.add_middleware(CountBody)


# A shared link must only open pages, never change someone's data. The page it opens decides: one that can change something opens without the words behind it,
# and where a word also only looks something up, that many words stay. linkCmd in static/index.html is the same rule.
WRITE_FNS = {"NOTE", "SUPPORT", "ALRT", "PORT", "WL", "FOLLOW", "STORE", "PAPER", "FILTER", "DISCORD", "LINK", "JOURNAL", "AIDESK", "UPDOWN"}
LINK_WORDS = {"IDEAS": 1, "LISTS": 1, "LEADERS": 1, "LEARN": 1, "SCREEN": 5}
WRITE_WORDS = re.compile(r"\b(ADD|DEL|CLEAR|RESET|DROP|NEW|USE|TEST|DIGEST|FDEL|NAME|RUN|ON|OFF|BUY|SELL|CANCEL|CONFIRM|HIDE|SHOW|POST|LIKE|SHARE|UNSHARE|COPY|ANSWER|REPORT|RESTORE|REMOVE|BAN|UNBAN|ALLOW|MILD|STAR|LB|DAILY|COMMANDS|FILINGS|MISSION)\b")


def safe_cmd(cmd):
    """The part of a command that may stand in a link."""
    out, alias = [], getattr(F, "FN_ALIAS", {})
    for part in str(cmd).split(";"):
        keep, room = [], None
        for x in part.upper().strip().lstrip("/ ").split():
            if room == 0:
                break
            keep.append(x)
            page = alias.get(x.lower(), x).upper()
            if page in WRITE_FNS:
                break
            room = LINK_WORDS.get(page) if room is None else room - 1
        line = " ".join(keep)
        if line and not WRITE_WORDS.search(line):
            out.append(line)
    return ";".join(out)[:80]


def link_code(uid):
    return uid + "-" + hmac.new(_key(), b"link:" + uid.encode(), hashlib.sha256).hexdigest()[:24]


@app.get("/auth/link")
def auth_link(request: Request):
    sess = read_session(request) if HOSTED else None
    if not sess or not OPEN_LOGIN:
        return RedirectResponse("/", status_code=303)
    url = (PUBLIC_URL or str(request.base_url).rstrip("/")) + "/auth/k/" + link_code(sess["u"])
    body = ('<p>Your portfolio, trade journal, watchlist, notes and alerts are saved to this browser. To use the same account on your phone or another computer, open this private link there:</p>'
            f'<input readonly value="{url}" onclick="this.select()"><small>Keep it private. Anyone with this link can open your account.</small><a class="b" href="/">Back to the terminal</a>')
    return HTMLResponse(LOGIN_PAGE.replace("__BODY__", body), headers={"Cache-Control": "no-store"})


@app.get("/auth/k/{code}")
def auth_key(code: str):
    uid, _, sig = code.rpartition("-")
    if not HOSTED or not OPEN_LOGIN or not re.fullmatch(r"[a-z0-9]{2,40}", uid or "") or not hmac.compare_digest(code, link_code(uid)) or not (ROOT / "data" / "users" / uid).exists():
        return RedirectResponse("/", status_code=303)
    r = RedirectResponse("/", status_code=303)
    r.set_cookie(COOKIE, make_session(uid, ""), max_age=MAX_AGE, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    return r


LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#07080f">
<title>Research Terminal</title><link rel="apple-touch-icon" href="/apple-touch-icon.png"><link rel="manifest" href="/manifest.json">
<style>html{background:#07080f}body{margin:0;color:#f5f7fc;font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;display:flex;flex-direction:column;min-height:100vh;min-height:100dvh;align-items:center;justify-content:center;box-sizing:border-box;padding:24px 16px;overflow-x:hidden;-webkit-font-smoothing:antialiased}
/* slow light behind one pane of clear glass, like the terminal itself */
.g{position:fixed;inset:0;z-index:-1;overflow:hidden;pointer-events:none}.g i{position:absolute;width:120vmax;height:120vmax;margin:-60vmax 0 0 -60vmax;border-radius:50%;will-change:transform;animation:g1 46s ease-in-out infinite alternate}
.g i:nth-child(1){left:12%;top:6%;background:radial-gradient(closest-side,rgba(124,92,255,.5),rgba(124,92,255,.17) 46%,transparent)}.g i:nth-child(2){left:92%;top:24%;animation:g2 58s ease-in-out infinite alternate;background:radial-gradient(closest-side,rgba(16,190,176,.4),rgba(16,190,176,.14) 46%,transparent)}
.g i:nth-child(3){left:20%;top:100%;animation:g2 52s ease-in-out infinite alternate-reverse;background:radial-gradient(closest-side,rgba(46,110,255,.4),rgba(46,110,255,.14) 46%,transparent)}
@keyframes g1{from{transform:translate3d(-4%,-3%,0)}to{transform:translate3d(9%,7%,0) scale(1.08)}}@keyframes g2{from{transform:translate3d(4%,-4%,0) scale(1.05)}to{transform:translate3d(-10%,8%,0)}}
.c{width:100%;max-width:400px;box-sizing:border-box;padding:34px 28px 24px;text-align:center;border-radius:30px;background:linear-gradient(180deg,rgba(255,255,255,.12),rgba(255,255,255,.05) 30%,rgba(255,255,255,.04));box-shadow:inset 0 0 0 1px rgba(255,255,255,.1),inset 0 1px 0 rgba(255,255,255,.34),0 30px 80px rgba(0,0,0,.35)}
h1{font-size:25px;font-weight:650;letter-spacing:-.4px;margin:12px 0 6px}p{color:#c6cddd;margin:0 0 12px}.c>p:first-of-type{font-size:16px;color:#dfe4f0}
a.b,button{display:block;width:100%;box-sizing:border-box;margin:14px 0 10px;padding:13px 18px;border-radius:999px;border:0;background:linear-gradient(180deg,rgba(255,255,255,.95),rgba(226,231,246,.84));box-shadow:inset 0 1px 0 #fff,0 8px 24px rgba(0,0,0,.26);color:#10121c;font-family:inherit;font-size:16px;font-weight:650;line-height:1.3;text-align:center;text-decoration:none;cursor:pointer;transition:transform .35s cubic-bezier(.3,1.5,.5,1),filter .15s}
button.q{margin-top:0;background:rgba(255,255,255,.1);box-shadow:inset 0 0 0 1px rgba(255,255,255,.14),inset 0 1px 0 rgba(255,255,255,.2);color:#fff}a.b:hover,button:hover{filter:brightness(1.07)}a.b:active,button:active{transform:scale(.97)}
input{width:100%;box-sizing:border-box;padding:13px 16px;border-radius:16px;border:1px solid rgba(255,255,255,.14);background:rgba(0,0,0,.28);color:#f5f7fc;font-family:inherit;font-size:16px;line-height:1.3;outline:none;transition:border-color .2s,box-shadow .2s}input::placeholder{color:#a3acc2}input:focus{border-color:rgba(255,255,255,.5);box-shadow:0 0 0 4px rgba(255,255,255,.09)}
a{color:#fff;text-underline-offset:3px}a:focus-visible,button:focus-visible{outline:2px solid rgba(255,255,255,.75);outline-offset:3px}#msg{min-height:22px;margin:8px 0;color:#ffd9d4}.lk{display:inline-block;padding:13px 8px;color:#b9c1d4;font-size:14px}
small{color:#a3acc2;font-size:13px;display:block;margin-top:16px;line-height:1.5}
@media(prefers-reduced-motion:reduce){.g i{animation:none}a.b,button{transition:none}}</style></head><body><div class="g" aria-hidden="true"><i></i><i></i><i></i></div><div class="c">
<script>try{Object.keys(localStorage).forEach(function(k){if(k.indexOf('rt_s_')===0||k==='rt_in'||k==='rt_pins')localStorage.removeItem(k);else if(k==='rt_ws3')localStorage.setItem(k,'{}')});sessionStorage.removeItem('rt_bounce')}catch(e){}if((window.name||'').charAt(0)==='[')window.name='';
function rtIn(){try{localStorage.setItem('rt_in','1')}catch(e){}}</script>
<svg aria-hidden="true" width="44" height="44" viewBox="0 0 26 26" fill="none" stroke="#f5b942" stroke-width="1.6" stroke-linecap="round"><path d="M7 4v18M19 3v15"/><rect x="4" y="9" width="6" height="9" rx="1.6" fill="#f5b942"/><rect x="16" y="6" width="6" height="8" rx="1.6" fill="#12131f"/></svg>
<h1>Research Terminal</h1><p>Stock research, charts, lessons and practice trading. Free.</p>__BODY__
<small>Your portfolio, trade journal, watchlist, notes and alerts are private to your account. Not financial advice. Free data can be delayed or wrong.</small></div></body></html>"""


@app.get("/login")
async def login(request: Request, e: str = "", reset: str = "", deleted: str = ""):
    if not HOSTED or (OPEN_LOGIN and not DEV_LOGIN) or (read_session(request) and not reset):
        return RedirectResponse("/", status_code=303)
    body = ""
    if e:
        body += '<p style="color:#ff7b72">Sign-in did not finish. Please try again.</p>'
    if deleted:
        body += '<p role="status">Your account was deleted.</p>'
    if LOGIN_MODE == "local":
        body += LOCAL_FORM.replace("__EMAIL__", "true" if EMAIL_ON else "false").replace("__SUPPORT__", SUPPORT_TEXT.replace("<", "&lt;"))
    elif LOGIN_MODE == "supabase":
        if SUPA_URL and SUPA_KEY:
            body += SUPA_FORM.replace("__URL__", json.dumps(SUPA_URL)).replace("__KEY__", json.dumps(SUPA_KEY))
        else:
            body += "<p>Sign-in is not set up yet. The owner needs to finish HOSTING.md.</p>"
    elif os.environ.get("DISCORD_CLIENT_ID") and os.environ.get("DISCORD_CLIENT_SECRET") and PUBLIC_URL:
        body += '<a class="b" href="/auth/discord">Sign in with Discord</a>'
    elif not DEV_LOGIN:
        body += "<p>Sign-in is not set up yet. The owner needs to finish HOSTING.md.</p>"
    if DEV_LOGIN:
        body += '<form action="/auth/dev"><input name="u" placeholder="test user name" required><button>Test sign-in (dev only)</button></form>'
    return HTMLResponse(LOGIN_PAGE.replace("__BODY__", body), headers={"Cache-Control": "no-store"})


# ---- local accounts: username + password kept on this server (salted scrypt hashes, never the password itself)
ACCOUNTS_FILE = ROOT / "data" / "accounts.json"


class _AccLock:
    """Lock for accounts.json that also works across processes (several workers, or admin.py while the site runs)."""
    def __init__(self):
        self.t = threading.Lock()
        self.f = None

    def __enter__(self):
        self.t.acquire()
        try:
            import fcntl
            ACCOUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.f = open(ACCOUNTS_FILE.with_suffix(".lock"), "w")
            fcntl.flock(self.f, fcntl.LOCK_EX)
        except ImportError:  # Windows personal install: one process, the thread lock is enough
            self.f = None
        except BaseException:  # no file handle left, for example. Give the lock back, or nobody ever signs in here again
            self.t.release()
            raise
        return self

    def __exit__(self, *a):
        try:
            if self.f is not None:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_UN)
                self.f.close()
        finally:
            self.f = None
            self.t.release()


ACC_LOCK = _AccLock()
CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _hash(secret, salt):
    try:
        return "scrypt$" + hashlib.scrypt(secret.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()
    except Exception:
        return "pbkdf2$" + hashlib.pbkdf2_hmac("sha256", secret.encode(), bytes.fromhex(salt), 400000).hex()


def _check(secret, salt, stored):
    if stored.startswith("pbkdf2$"):
        calc = "pbkdf2$" + hashlib.pbkdf2_hmac("sha256", secret.encode(), bytes.fromhex(salt), 400000).hex()
    else:
        calc = _hash(secret, salt)
    return hmac.compare_digest(calc, stored)


class AccountsDown(Exception):
    """The accounts file is there but cannot be read."""


@app.exception_handler(AccountsDown)
async def _accounts_down(request, e):
    return JSONResponse({"error": "Accounts cannot be read right now. Nothing was changed. Try again in a few minutes."}, status_code=503)


def _accounts():
    """No file: no accounts yet. A file that cannot be read is something else: whoever saved after that would wipe everybody else."""
    try:
        a = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
        if not isinstance(a, dict):
            raise ValueError("not a list of accounts")
        return a
    except FileNotFoundError:
        return {}
    except Exception as e:
        F.loop_log("accounts file", RuntimeError(type(e).__name__))
        raise AccountsDown() from None


_SV = {"mtime": None, "map": {}}


def _sess_versions():
    """uid -> session version, re-read only when accounts.json changes."""
    try:
        m = ACCOUNTS_FILE.stat().st_mtime_ns
    except Exception:
        return {}
    if _SV["mtime"] != m:
        try:
            acc = _accounts()
        except AccountsDown:  # whoever is signed in stays signed in
            return _SV["map"]
        _SV["map"] = {u["uid"]: int(u.get("sv", 0)) for u in acc.values() if isinstance(u, dict) and "uid" in u}
        _SV["mtime"] = m
    return _SV["map"]


def _save_accounts(a, fewer=1):
    """fewer: how many accounts may be missing compared with the file. One can be deleted at a time, admin.py says so when it is more."""
    ACCOUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if len(_accounts()) - len(a) > fewer:
        F.loop_log("accounts file", RuntimeError(f"refused to save {len(a)} accounts over {len(_accounts())}"))
        raise AccountsDown()
    _keep_copy()
    _write_accounts(ACCOUNTS_FILE, a)
    _SV["mtime"] = None


def _write_accounts(f, a):
    tmp = f.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as fh:
        fh.write(json.dumps(a))
        fh.flush()
        os.fsync(fh.fileno())  # on the disk before it takes the old one's place, also when the power goes
    os.replace(tmp, f)


def _copies():
    return sorted((ACCOUNTS_FILE.parent / "accounts_copies").glob("accounts-*.json"))


def _keep_copy():
    """Before the first change of a day: the file as it was, kept for a week."""
    f = ACCOUNTS_FILE.parent / "accounts_copies" / f"accounts-{dt.date.today().isoformat()}.json"
    try:
        if ACCOUNTS_FILE.exists() and not f.exists():
            f.parent.mkdir(mode=0o700, exist_ok=True)
            _write_accounts(f, _accounts())
            for old in _copies()[:-7]:
                old.unlink()
    except OSError as e:
        F.loop_log("accounts copy", e)


def forget_in_copies(uid):
    """A deleted account is deleted from the copies too. Call with ACC_LOCK held."""
    for f in _copies():
        try:
            a = json.loads(f.read_text(encoding="utf-8"))
            _write_accounts(f, {k: v for k, v in a.items() if not (isinstance(v, dict) and v.get("uid") == uid)})
        except Exception:
            f.unlink(missing_ok=True)


def _new_code():
    return "-".join("".join(secrets.choice(CODE_CHARS) for _ in range(4)) for _ in range(4))


def _norm_code(c):
    return re.sub(r"[^A-Z0-9]", "", str(c).upper())


IP_HEADERS = [h.strip().lower() for h in (os.environ.get("RT_IP_HEADER", "") or "x-vercel-forwarded-for,x-real-ip,x-forwarded-for").split(",") if h.strip()]


def _client_ip(request):
    for h in IP_HEADERS:
        v = request.headers.get(h, "").split(",")[0].strip()
        if v:
            return v[:60]
    return _peer(request)


def _peer(request):
    """The address our own front door saw (Tailscale and Caddy write it themselves). For somebody who comes through Vercel that is one of Vercel's."""
    return (request.client.host if request.client else "?")[:60]


@app.post("/auth/local/{action}")
async def auth_local(action: str, request: Request):
    if not (HOSTED and LOGIN_MODE == "local"):
        return JSONResponse({"error": "Not available."}, status_code=400)
    try:
        d = await request.json()
    except Exception:
        d = {}
    name = str(d.get("username", "")).strip().lower()
    pw = str(d.get("password", ""))
    ip = _client_ip(request)
    # With DIRECT_URL this server's own address is easy to find. Whoever talks to it straight can write any address into the Vercel header _client_ip
    # reads, so those are counted by the address they really come from too. Ten times as many, because many people share one of Vercel's.
    peer = _peer(request)
    if not allow("peer:" + peer, AUTH_PER_IP * 10):
        return JSONResponse({"error": "Too many tries. Wait a minute and try again."}, status_code=429)
    if action == "forgot":
        return await forgot_password(d, ip)
    if not allow("auth:" + ip, AUTH_PER_IP) or (action != "signin" and not allow(f"authu:{action[:9]}:{name[:20]}:{ip}", 12)):
        return JSONResponse({"error": "Too many tries. Wait a minute and try again."}, status_code=429)
    if not re.fullmatch(r"[a-z0-9_]{3,20}", name):
        return JSONResponse({"error": "Username: 3 to 20 letters, numbers or underscores."}, status_code=400)
    if action in ("signup", "reset", "resetlink") and not (8 <= len(pw) <= 200):
        return JSONResponse({"error": "Password needs at least 8 characters."}, status_code=400)

    def work():
        if action == "signin":
            with ACC_LOCK:
                u = _accounts().get(name)
            known = bool(u) and hmac.compare_digest(request.cookies.get(DEVICE, ""), _device(u["uid"]))
            per = f"wrong:{name}:" + ("device" if known else ip)  # only wrong tries count, and those of a stranger never against the owner's own devices
            if _used(per, 60) >= 12 or (not known and _used("wrong:" + name, 86400) >= WRONG_A_DAY):
                return {"error": "Too many wrong passwords for this name. Wait a while, sign in on a device you have used before, or tap Forgot password."}, 429
            if not _check(pw, *((u["salt"], u["pw"]) if u else NOBODY)) or not u:  # a name that does not exist takes as long as a wrong password
                allow(per, 12)
                allow("wrong:" + name, WRONG_A_DAY, 86400)
                return {"error": "Wrong username or password."}, 401
            return {"ok": True, "uid": u["uid"], "v": int(u.get("sv", 0))}, 200
        if action == "signup":  # slow password hashing happens before taking the shared lock
            acc = _accounts()
            if name in acc:
                return {"error": "That username is taken."}, 409
            if len(acc) >= MAX_ACCOUNTS:
                return {"error": "The terminal is full right now. Ask in the Discord when new spots open."}, 403
            if not allow("signup:" + ip, SIGNUPS_PER_IP, 3600) or not allow("signup-peer:" + peer, SIGNUPS_PER_PEER, 3600) or not allow("signup:all", SIGNUPS_PER_HOUR, 3600):
                return {"error": "Too many new accounts right now. Try again in a little while."}, 429
            code, salt = _new_code(), secrets.token_hex(16)
            pre = {"uid": "u" + secrets.token_hex(10), "salt": salt, "pw": _hash(pw, salt), "rc": _hash(_norm_code(code), salt)}
        with ACC_LOCK:
            acc = _accounts()
            u = acc.get(name)
            if action == "signup":
                if u:
                    return {"error": "That username is taken."}, 409
                if len(acc) >= MAX_ACCOUNTS:
                    return {"error": "The terminal is full right now. Ask in the Discord when new spots open."}, 403
                u = {**pre, "created": dt.datetime.now().isoformat(timespec="seconds")}
                acc[name] = u
                _save_accounts(acc)
                return {"ok": True, "uid": u["uid"], "code": code}, 200
            if action == "reset":
                if not u or not _check(_norm_code(d.get("code", "")), u["salt"], u["rc"]):
                    return {"error": "That username and recovery code do not match."}, 401
                code = _set_password(u, pw)
                _save_accounts(acc)
                _quiet(u["uid"])
                return {"ok": True, "uid": u["uid"], "code": code, "v": u["sv"]}, 200
            if action == "resetlink":
                rt = (u or {}).get("rt") or {}
                tok = str(d.get("token", ""))
                if not u or not rt or rt.get("exp", 0) < time.time() or not hmac.compare_digest(hashlib.sha256(tok.encode()).hexdigest(), rt.get("h", "")):
                    return {"error": "That reset link has expired or was already used. Ask for a new one."}, 401
                u.pop("rt", None)
                code = _set_password(u, pw)
                _save_accounts(acc)
                _quiet(u["uid"])
                return {"ok": True, "uid": u["uid"], "code": code, "v": u["sv"]}, 200
            return {"error": "Unknown action."}, 400
    out, status = await run_in_threadpool(work)
    if not out.get("ok"):
        return JSONResponse(out, status_code=status)
    r = signed_in(out["uid"], name, out.get("v", 0), _device(out["uid"]))
    r.status_code = 200
    r.body = json.dumps({"ok": True, "code": out.get("code")}).encode()
    r.headers["content-type"] = "application/json"
    r.headers["content-length"] = str(len(r.body))
    if "location" in r.headers:
        del r.headers["location"]
    return r


WRONG_A_DAY = 100  # wrong passwords for one name in a day, after which only devices that have signed in to it before may go on
NOBODY = ("00" * 16, "scrypt$" + "0" * 64)
DEVICE = "rt_k"


def _device(uid):
    """Marks a browser that has signed in to this account before. It opens nothing, it only keeps strangers' wrong tries from locking its owner out."""
    return hmac.new(_key(), b"device:" + uid.encode(), hashlib.sha256).hexdigest()[:32]


def _used(key, window):
    now = time.time()
    return sum(1 for t in tuple(HITS.get(key, ())) if now - t <= window)


MAX_ACCOUNTS = int(os.environ.get("RT_MAX_ACCOUNTS", "10000") or 10000)
SIGNUPS_PER_HOUR = int(os.environ.get("RT_SIGNUPS_PER_HOUR", "1000") or 1000)
SIGNUPS_PER_IP = int(os.environ.get("RT_SIGNUPS_PER_IP", "60") or 60)  # per hour; phone carriers share one address across many people
SIGNUPS_PER_PEER = int(os.environ.get("RT_SIGNUPS_PER_PEER", "300") or 300)  # per hour, by the address the server itself sees. Below SIGNUPS_PER_HOUR, so nobody alone can close the door
AUTH_PER_IP = int(os.environ.get("RT_AUTH_PER_IP", "120") or 120)  # sign-in and sign-up tries per minute per address (per-username guessing stays at 12)
RESEND_KEY = os.environ.get("RESEND_API_KEY", "").strip()
RESEND_FROM = os.environ.get("RESEND_FROM", "").strip()
SUPPORT_TEXT = os.environ.get("RT_SUPPORT_TEXT", "").strip() or "Ask the site admin in the Discord to reset it for you."
EMAIL_ON = bool(RESEND_KEY and RESEND_FROM and PUBLIC_URL)


def _set_password(u, pw):
    """New password + new recovery code; bumping sv signs out every other device."""
    code, salt = _new_code(), secrets.token_hex(16)
    u.update({"salt": salt, "pw": _hash(pw, salt), "rc": _hash(_norm_code(code), salt), "sv": int(u.get("sv", 0)) + 1})
    return code


def _quiet(uid, keep=""):
    """Whoever was signed in on another device until now gets no more of this account's alerts there. keep: the device that did this."""
    try:
        import rt_push
        rt_push.forget(uid, keep if re.fullmatch(r"[0-9a-f]{24}", str(keep)) else "")
    except Exception as e:
        F.loop_log("forget push devices", e)


def _find_account(acc, who):
    who = str(who or "").strip().lower()
    if who in acc:
        return who, acc[who]
    if "@" in who:
        for k, v in acc.items():
            if isinstance(v, dict) and v.get("email") == who:
                return k, v
    return None, None


def send_email(to, subject, html):
    r = requests.post("https://api.resend.com/emails", timeout=20, headers={"Authorization": "Bearer " + RESEND_KEY, "Content-Type": "application/json"},
                      json={"from": RESEND_FROM, "to": [to], "subject": subject, "html": html})
    r.raise_for_status()


async def forgot_password(d, ip):
    generic = {"ok": True, "msg": "If that account has an email saved, a reset link is on its way. It works for 30 minutes. Check spam too."}
    if not EMAIL_ON:
        return JSONResponse({"ok": False, "error": "Email reset is not switched on for this site yet. Use your recovery code, or: " + SUPPORT_TEXT}, status_code=400)
    if not allow("forgot:" + ip, 5, 3600):
        return JSONResponse({"error": "Too many reset requests. Try again in an hour."}, status_code=429)

    def work():
        with ACC_LOCK:
            acc = _accounts()
            name, u = _find_account(acc, d.get("who") or d.get("username"))
            if not u or not u.get("email") or not allow("forgotu:" + name, 3, 3600):
                return None
            tok = secrets.token_urlsafe(24)
            u["rt"] = {"h": hashlib.sha256(tok.encode()).hexdigest(), "exp": time.time() + 1800}
            _save_accounts(acc)
            return name, u["email"], tok
    got = await run_in_threadpool(work)
    if got:
        name, email, tok = got
        link = f"{PUBLIC_URL}/login?reset={name}.{tok}"
        try:
            await run_in_threadpool(send_email, email, "Reset your Research Terminal password",
                                    f'<p>Someone asked to reset the password for <b>{name}</b> on Research Terminal.</p><p><a href="{link}">Choose a new password</a> (works for 30 minutes, once).</p>'
                                    '<p>If this was not you, ignore this email. Your password stays the same.</p>')
        except Exception as e:
            F.loop_log("reset email", e)
    return JSONResponse(generic)


def _session_uid(request):
    sess = read_session(request) if HOSTED else None
    return sess["u"] if sess else None


def _my_account(acc, uid):
    for k, v in acc.items():
        if isinstance(v, dict) and v.get("uid") == uid:
            return k, v
    return None, None


@app.get("/auth/account")
def account_info(request: Request):
    uid = _session_uid(request)
    if not HOSTED:
        return {"mode": "personal"}
    if not uid:
        return JSONResponse({"error": "Please sign in again."}, status_code=401)
    name, u = _my_account(_accounts(), uid) if LOGIN_MODE == "local" else (None, None)
    em = (u or {}).get("email", "")
    masked = (em[:2] + "***" + em[em.index("@"):]) if "@" in em else ""
    return {"mode": LOGIN_MODE, "username": name or "", "email": masked, "created": (u or {}).get("created", "")[:10], "email_reset": EMAIL_ON,
            "support": SUPPORT_TEXT}


@app.post("/auth/account/{action}")
async def account_action(action: str, request: Request):
    uid = _session_uid(request)
    if not (HOSTED and LOGIN_MODE == "local" and uid):
        return JSONResponse({"error": "Account settings are only for signed-in accounts on the hosted site."}, status_code=400)
    try:
        d = await request.json()
    except Exception:
        d = {}
    if not allow("acct:" + uid, 10):
        return JSONResponse({"error": "Too many tries. Wait a minute."}, status_code=429)
    pw = str(d.get("password", ""))

    def work():
        with ACC_LOCK:
            acc = _accounts()
            name, u = _my_account(acc, uid)
            if not u:
                return {"error": "Account not found."}, 404
            if not _check(pw, u["salt"], u["pw"]):
                return {"error": "Your current password is not right."}, 401
            if action == "password":
                new = str(d.get("new", ""))
                if not 8 <= len(new) <= 200:
                    return {"error": "New password needs at least 8 characters."}, 400
                code = _set_password(u, new)
                _save_accounts(acc)
                _quiet(uid, d.get("device"))
                return {"ok": True, "code": code, "relogin": (name, u["uid"], u["sv"]), "msg": "Password changed. Other devices are signed out. Here is your new recovery code."}, 200
            if action == "recovery":
                code = _new_code()
                u["rc"] = _hash(_norm_code(code), u["salt"])
                _save_accounts(acc)
                return {"ok": True, "code": code, "msg": "New recovery code. The old one no longer works."}, 200
            if action == "email":
                em = str(d.get("email", "")).strip().lower()
                if em and not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[a-z]{2,}", em):
                    return {"error": "That does not look like an email address."}, 400
                if em and any(isinstance(v, dict) and v.get("email") == em and k != name for k, v in acc.items()):
                    return {"error": "That email is already on another account."}, 409
                if em:
                    u["email"] = em
                else:
                    u.pop("email", None)
                _save_accounts(acc)
                return {"ok": True, "msg": "Email saved. It is only used for password resets." if em else "Email removed."}, 200
            if action == "signout_all":
                u["sv"] = int(u.get("sv", 0)) + 1
                _save_accounts(acc)
                _quiet(uid, d.get("device"))
                return {"ok": True, "relogin": (name, u["uid"], u["sv"]), "msg": "Signed out everywhere else."}, 200
            if action == "delete":
                if str(d.get("confirm", "")).strip().upper() != "DELETE":
                    return {"error": "Type DELETE to confirm."}, 400
                del acc[name]
                _save_accounts(acc)
                forget_in_copies(uid)
                try:
                    F.forget_user(uid)
                except Exception:
                    pass
                import shutil
                shutil.rmtree(ROOT / "data" / "users" / uid, ignore_errors=True)
                return {"ok": True, "deleted": True, "msg": "Account deleted."}, 200
            return {"error": "Unknown action."}, 400
    out, status = await run_in_threadpool(work)
    if not out.get("ok"):
        return JSONResponse(out, status_code=status)
    rel = out.pop("relogin", None)
    resp = JSONResponse(out)
    if rel:
        resp.set_cookie(COOKIE, make_session(rel[1], rel[0], rel[2]), max_age=MAX_AGE, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    if out.get("deleted"):
        resp.delete_cookie(COOKIE)
        resp.delete_cookie(DEVICE, path="/auth/")
    return resp


# ---------- Discord slash commands. Discord signs every request; anything without a valid signature is refused.
def _discord_sig_ok(body, sig, ts):
    pk = os.environ.get("DISCORD_PUBLIC_KEY", "").strip()
    if not (pk and sig and ts):
        return False
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pk)).verify(bytes.fromhex(sig), ts.encode() + body)
        return abs(time.time() - int(ts)) < 300
    except Exception:
        return False


def _discord_followup(token, msg):
    try:
        requests.patch(f"https://discord.com/api/v10/webhooks/{F.discord_app_id()}/{token}/messages/@original", json=msg, timeout=20)
    except Exception as e:
        F.loop_log("discord command reply", e)


@app.post("/api/discord/interactions")
async def discord_interactions(request: Request):
    body = await request.body()
    if not _discord_sig_ok(body, request.headers.get("X-Signature-Ed25519", ""), request.headers.get("X-Signature-Timestamp", "")):
        return JSONResponse({"error": "bad signature"}, status_code=401)
    d = json.loads(body or b"{}")
    if d.get("type") == 1:
        return JSONResponse({"type": 1})
    if d.get("type") not in (2, 3):
        return JSONResponse({"type": 4, "data": {"content": "Not supported.", "flags": 64}})
    gs = F.discord_guilds()
    if not d.get("guild_id") or (gs and str(d["guild_id"]) not in gs):
        return JSONResponse({"type": 4, "data": {"content": "These commands only work in the Giggy's Terminal servers.", "flags": 64}})
    u = (d.get("member") or {}).get("user") or d.get("user") or {}
    did, dname = str(u.get("id", "")), u.get("global_name") or u.get("username") or ""
    if not allow("d:" + did, 8):
        return JSONResponse({"type": 4, "data": {"content": "Slow down a little and try again in a minute.", "flags": 64}})
    data = d.get("data") or {}
    if d["type"] == 3:  # a button under one of our messages
        def pressed():
            try:
                import rt_updown
                return rt_updown.press(data.get("custom_id"), did)
            except Exception as e:
                F.loop_log("discord button", e)
                return {"content": "Something went wrong. Try again in a minute.", "flags": 64, "allowed_mentions": {"parse": []}}
        return JSONResponse({"type": 4, "data": await run_in_threadpool(pressed)})
    name, opts = data.get("name", ""), {o.get("name"): o.get("value") for o in data.get("options") or []}

    def answer():
        try:
            return F.discord_cmd(name, opts, did, dname)
        except Exception as e:
            F.loop_log("discord command", e)
            return {"content": "Something went wrong. Try again in a minute.", "allowed_mentions": {"parse": []}}
    ticker = str(opts.get("ticker") or "").upper().strip().lstrip("$")
    if name != "ideas" or not F.ok_ticker_text(ticker):   # quick file reads and mistakes: answer straight away (so private replies stay private)
        return JSONResponse({"type": 4, "data": await run_in_threadpool(answer)})
    token = d.get("token", "")

    def later():
        _discord_followup(token, answer())
    threading.Thread(target=later, daemon=True).start()
    return JSONResponse({"type": 5})


DISCORD_HOOK = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()


@app.post("/api/share/discord")
async def share_discord(request: Request):
    """Post a page (picture + link) to the community's Discord channel through a webhook the owner set up."""
    if not re.match(r"^https://(discord\.com|discordapp\.com)/api/webhooks/\d+/[\w-]+$", DISCORD_HOOK):
        return JSONResponse({"error": "Sharing to Discord is not switched on for this site yet."}, status_code=400)
    sess = read_session(request) if HOSTED else None
    key = (sess or {}).get("u") or "local"
    if HOSTED and not sess:
        return JSONResponse(SIGN_IN, status_code=401)

    def sharer():
        """(public name, why not). The name people sign in with is never shown."""
        tok = S.USER.set((sess or {}).get("u"))
        try:
            nm = F.my_name()
            return nm, ("Your account can no longer share here." if F.is_banned() else "Pick a public name first, on the Ideas page. It is shown with what you share." if not nm
                        else f"New accounts can share here after {F.REPORT_MIN_DAYS} days." if F.acct_age_days() < F.REPORT_MIN_DAYS else "")
        finally:
            S.USER.reset(tok)
    who, no = await run_in_threadpool(sharer) if HOSTED else ("someone", "")
    if no:
        return JSONResponse({"error": no}, status_code=403)
    if not allow("dshare:" + key, 6, 3600) or not allow("dshare:all", 120, 3600):
        return JSONResponse({"error": "You have shared a lot in the last hour. Try again a bit later."}, status_code=429)
    try:
        d = await request.json()
    except Exception:
        d = {}
    title = re.sub(r"[`*_~|>@#]", "", str(d.get("title", "")))[:90] or "a page"
    cmd = re.sub(r"[^A-Za-z0-9 .=^&;:/_-]", "", str(d.get("cmd", "")))[:80]
    cmd = safe_cmd(cmd)
    if d.get("trade") is not None:  # a card of one trade from the journal: what it was is worded here, not by whoever sends it
        def about():
            import rt_journal
            tok = S.USER.set((sess or {}).get("u"))
            try:
                return rt_journal.card_title(d["trade"])
            finally:
                S.USER.reset(tok)
        try:
            title, cmd, d["note"] = await run_in_threadpool(about), "", ""
        except Exception as e:
            return JSONResponse({"error": str(e) if type(e) is ValueError else "That did not work. Try again in a minute."}, status_code=400)
    note = re.sub(r"@(everyone|here)|<@[!&]?\d+>", "", str(d.get("note", "")))
    note = re.sub(r"(https?://|www\.)\S*|[\[\]()<>`]|discord\.gg/\S*", "", note, flags=re.I)[:200].strip()
    title = re.sub(r"(https?://|www\.)\S*|[\[\]()<>]", "", title, flags=re.I)[:90] or "a page"
    base = PUBLIC_URL or str(request.base_url).rstrip("/")
    from urllib.parse import quote
    link = base + "/?q=" + quote(cmd) if cmd else base
    content = f"**{F._dc(who)}** shared **{title}**" + (f": {note}" if note else "") + f"\n<{link}>"
    img = None
    raw = str(d.get("image", ""))
    if raw.startswith("data:image/png;base64,") and len(raw) < 3_000_000:
        try:
            img = base64.b64decode(raw.split(",", 1)[1])
        except Exception:
            img = None
    if img is not None and not img.startswith(b"\x89PNG\r\n\x1a\n"):
        return JSONResponse({"error": "That is not a picture of a page."}, status_code=400)

    def post():
        payload = {"content": content, "username": "Research Terminal", "allowed_mentions": {"parse": []}}
        if img:
            r = requests.post(DISCORD_HOOK, data={"payload_json": json.dumps(payload)}, files={"file": ("chart.png", img, "image/png")}, timeout=20)
        else:
            r = requests.post(DISCORD_HOOK, json=payload, timeout=20)
        return r.status_code
    try:
        code = await run_in_threadpool(post)
    except Exception:
        code = 0
    if code not in (200, 204):
        return JSONResponse({"error": "Discord did not accept it. Try again in a minute."}, status_code=502)
    return {"ok": True}


PREF_KEYS = {"look", "layout", "start", "chart_add", "compact", "strip", "news", "tz", "beginner", "autorefresh", "chart_ind", "chart_iv", "pins", "phone2", "desk2", "desks", "ai18"}
PREF_LONG = {"desks": 6000, "pins": 80, "chart_ind": 120}  # the rest are short words


def _prefs_file(request):
    uid = _session_uid(request)
    if HOSTED and not uid:
        return None
    d = ROOT / "data" / ("users/" + uid if uid else "")
    d.mkdir(parents=True, exist_ok=True)
    return d / "prefs.json"


@app.get("/api/prefs")
def prefs_get(request: Request):
    f = _prefs_file(request)
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f and f.exists() else {}
    except Exception:
        return {}


@app.post("/api/prefs")
async def prefs_set(request: Request):
    f = _prefs_file(request)
    if not f:
        return JSONResponse({"error": "Please sign in again."}, status_code=401)
    try:
        d = await request.json()
    except Exception:
        d = {}

    def save():
        tok = S.USER.set(_session_uid(request))
        try:
            with F.ulock("prefs"):
                cur = F.own_read(f, {})
                cur.update({k: str(v)[:PREF_LONG.get(k, 40)] for k, v in (d or {}).items() if k in PREF_KEYS and len(str(v)) <= PREF_LONG.get(k, 1000)})
                F.wjson(f, cur)
                return cur
        finally:
            S.USER.reset(tok)
    try:
        return await run_in_threadpool(save)
    except (OSError, RuntimeError) as e:
        F.loop_log("settings", e)
        return JSONResponse({"error": "Your settings could not be saved right now. Try again in a few minutes."}, status_code=503)


@app.get("/api/export")
def export_data(request: Request):
    import io, zipfile
    from fastapi.responses import Response
    uid = _session_uid(request)
    base = ROOT / "data" / "users" / uid if uid else None
    if HOSTED and not uid:
        return JSONResponse({"error": "Please sign in again."}, status_code=401)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if base is not None and base.exists():
            for f in base.rglob("*"):
                if f.is_file() and f.name not in ("ntfy_topic.txt", "ntfy_on", "push.json", "a_day.json", "once.json") and f.suffix != ".lock":
                    z.write(f, f.relative_to(base))
        elif not HOSTED:
            for n in ("portfolio.csv", "data/watchlist.json", "data/watchlists.json", "data/alerts.json", "data/screens.json"):
                if (ROOT / n).exists():
                    z.write(ROOT / n, n)
            if (ROOT / "data" / "notes").exists():
                for f in (ROOT / "data" / "notes").rglob("*"):
                    if f.is_file():
                        z.write(f, f.relative_to(ROOT))
        try:
            for name, text in F.my_csvs(uid):
                z.writestr(name, text)
        except Exception as e:   # the raw files still download
            F.loop_log("export csv", e)
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="research-terminal-my-data.zip"', "Cache-Control": "no-store"})


LOCAL_FORM = """<p id="nw" style="font-size:14px;margin:0">New here? Pick a username and password, then tap <b style="color:#fff">Create account</b>. No email needed.</p>
<div id="msg" role="status"></div>
<div id="forms"><form id="f1" onsubmit="return go(event,'signin')"><input id="un" placeholder="Username" autocomplete="username" autocapitalize="none" required>
<input id="pw" type="password" placeholder="Password (8+ characters)" autocomplete="current-password" required style="margin-top:8px">
<input id="rc" placeholder="Recovery code" aria-label="Recovery code, like ABCD-EFGH-JKLM-NPQR" autocapitalize="characters" style="margin-top:8px;display:none">
<button id="b1">Sign in</button></form>
<button id="b2" class="q" onclick="go(event,'signup')">Create account</button>
<a href="#" id="fg" class="lk" onclick="return forgot(event)">Forgot password?</a>
<a href="/login" id="bk" class="lk" style="display:none">Back to sign in</a></div>
<div id="fpick" style="display:none;text-align:left">
 <div id="femail"><p style="margin:4px 0">Get a reset link by email (only works if you saved an email in Settings).</p>
 <input id="who" placeholder="Username or email" autocapitalize="none"><button onclick="sendLink(event)">Email me a reset link</button></div>
 <p style="margin:14px 0 4px">Have your recovery code? <a href="#" onclick="return useCode(event)">Reset with the code</a></p>
 <p style="margin:10px 0 4px">Lost both? __SUPPORT__</p>
 <div style="text-align:center"><a href="/login" class="lk">Back to sign in</a></div></div>
<div id="done" style="display:none"><p>Save this recovery code somewhere safe (a notes app or password manager). It resets your password if you forget it, and it is shown once.</p>
<input id="code" readonly onclick="this.select()" style="text-align:center;font:600 17px ui-monospace,monospace;letter-spacing:1px"><button type="button" class="q" onclick="copyCode(this)">Copy the code</button><a class="b" href="/?new=1">I saved it, open the terminal</a></div>
<script>
const $=i=>document.getElementById(i);let resetMode=false,linkTok='';const EMAIL=__EMAIL__;function say(t){$('msg').textContent=t;}
if(!EMAIL)$('femail').style.display='none';
const rq=new URLSearchParams(location.search).get('reset');
if(rq&&rq.includes('.')){const i=rq.indexOf('.');$('un').value=rq.slice(0,i);linkTok=rq.slice(i+1);$('nw').style.display='none';$('un').readOnly=true;$('pw').placeholder='New password (8+ characters)';
 $('pw').autocomplete='new-password';$('b1').textContent='Save new password';$('b2').style.display='none';$('fg').style.display='none';say('Choose a new password for '+$('un').value+'.');$('bk').style.display='';}
function forgot(e){e.preventDefault();$('nw').style.display='none';$('forms').style.display='none';$('fpick').style.display='block';say('');return false;}
function useCode(e){e.preventDefault();resetMode=true;$('fpick').style.display='none';$('forms').style.display='block';$('rc').style.display='block';$('pw').placeholder='New password (8+ characters)';
 $('b1').textContent='Reset password';$('b2').style.display='none';$('fg').style.display='none';$('bk').style.display='';say('Enter your username, your recovery code and a new password.');return false;}
function copyCode(b){const c=$('code'),no=()=>{c.select();b.textContent='Select the code and copy it';};
 (navigator.clipboard?navigator.clipboard.writeText(c.value):Promise.reject()).then(()=>{b.textContent='Copied';},no);}
async function sendLink(e){e.preventDefault();const who=$('who').value.trim();if(!who)return say('Type your username or email first.');say('Sending...');
 try{const r=await fetch('/auth/local/forgot',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({who})});const d=await r.json().catch(()=>({}));say(d.msg||d.error||'Try again.');}
 catch(x){say('Could not reach the server. Try again.');}}
async function go(e,mode){e.preventDefault();if(resetMode)mode='reset';if(linkTok)mode='resetlink';
 const body={username:$('un').value.trim(),password:$('pw').value,code:$('rc').value,token:linkTok};
 if(!body.username||body.password.length<8){say('Enter a username and a password of 8+ characters.');return false;}
 say('Working...');
 try{const r=await fetch('/auth/local/'+mode,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const d=await r.json().catch(()=>({}));
  if(!r.ok||!d.ok){say(d.error||'That did not work. Try again.');return false;}
  rtIn();if(d.code){say('');$('nw').style.display='none';$('forms').style.display='none';$('code').value=d.code;$('done').style.display='block';history.replaceState(null,'','/login');}else{location.href='/?new=1';}
 }catch(x){say('Could not reach the server. Try again.');}
 return false;}
</script>"""


SUPA_FORM = """<div id="msg" role="status"></div>
<form id="f" onsubmit="return go(event,'in')"><input id="em" type="email" placeholder="Email" autocomplete="email" required>
<input id="pw" type="password" placeholder="Password (8+ characters)" autocomplete="current-password" minlength="8" required style="margin-top:8px">
<button id="b1">Sign in</button></form>
<button id="b2" class="q" onclick="go(event,'up')">Create account</button>
<a href="#" id="fg" class="lk" onclick="go(event,'forgot')">Forgot password?</a>
<script>
const U=__URL__,K=__KEY__,H={'apikey':K,'Content-Type':'application/json'};const $=i=>document.getElementById(i);
function say(t){$('msg').textContent=t;}
async function finish(tok){const r=await fetch('/auth/supabase',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:tok})});
 if(r.ok){rtIn();location.href='/';}else{say('Sign-in did not finish. Try again.');}}
const rec=new URLSearchParams(location.hash.slice(1));
if(rec.get('type')==='recovery'&&rec.get('access_token')){$('em').style.display='none';$('em').required=false;$('b2').style.display='none';$('fg').style.display='none';$('b1').textContent='Save new password';say('Choose a new password.');}
async function go(e,mode){e.preventDefault();const em=$('em').value.trim(),pw=$('pw').value;
 try{
  if(rec.get('type')==='recovery'&&rec.get('access_token')){if(pw.length<8)return say('Use at least 8 characters.'),false;
   const r=await fetch(U+'/auth/v1/user',{method:'PUT',headers:{...H,'Authorization':'Bearer '+rec.get('access_token')},body:JSON.stringify({password:pw})});
   if(!r.ok)return say('That link expired. Ask for a new one.'),false;history.replaceState(null,'','/login');return finish(rec.get('access_token')),false;}
  if(mode==='forgot'){if(!em)return say('Type your email first.'),false;
   await fetch(U+'/auth/v1/recover?redirect_to='+encodeURIComponent(location.origin+'/login'),{method:'POST',headers:H,body:JSON.stringify({email:em})});
   return say('If that email has an account, a reset link is on its way.'),false;}
  if(!em||pw.length<8)return say('Enter your email and a password of 8+ characters.'),false;
  say('Working...');
  const url=mode==='up'?U+'/auth/v1/signup':U+'/auth/v1/token?grant_type=password';
  const r=await fetch(url,{method:'POST',headers:H,body:JSON.stringify({email:em,password:pw})});const d=await r.json().catch(()=>({}));
  if(d.access_token)return finish(d.access_token),false;
  if(mode==='up'&&r.ok)return say('Account created. Check your email to confirm it, then sign in.'),false;
  say(mode==='up'?(d.msg||d.error_description||'Could not create the account.'):'Wrong email or password.');
 }catch(x){say('Could not reach the sign-in service. Try again.');}
 return false;}
</script>"""


@app.post("/auth/supabase")
async def auth_supabase(request: Request):
    if not (HOSTED and LOGIN_MODE == "supabase" and SUPA_URL and SUPA_KEY):
        return JSONResponse({"ok": False}, status_code=400)
    try:
        tok = str((await request.json()).get("token", ""))[:4000]
        u = await run_in_threadpool(supabase_user, tok)
        uid = "s" + re.sub(r"[^a-f0-9]", "", str(u["id"]).lower())
        if len(uid) != 33:
            raise ValueError("bad id")
        r = signed_in(uid, str(u.get("email") or "account"))
        r.status_code = 200
        return r
    except Exception:
        return JSONResponse({"ok": False}, status_code=401)


def supabase_user(token):
    r = requests.get(SUPA_URL + "/auth/v1/user", headers={"apikey": SUPA_KEY, "Authorization": "Bearer " + token}, timeout=15)
    r.raise_for_status()
    return r.json()


@app.get("/auth/discord")
def auth_discord():
    if not HOSTED:
        return RedirectResponse("/", status_code=303)
    state = secrets.token_urlsafe(18)
    scope = "identify guilds" if os.environ.get("DISCORD_GUILD_ID", "").strip() else "identify"
    q = urlencode({"client_id": os.environ.get("DISCORD_CLIENT_ID", ""), "response_type": "code", "redirect_uri": PUBLIC_URL + "/auth/callback",
                   "scope": scope, "state": state, "prompt": "none"})
    r = RedirectResponse("https://discord.com/oauth2/authorize?" + q, status_code=303)
    r.set_cookie("rt_state", state, max_age=600, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    return r


@app.get("/auth/callback")
def auth_callback(request: Request, code: str = "", state: str = ""):
    if not HOSTED or not code or not state or not hmac.compare_digest(state, request.cookies.get("rt_state", "")):
        return RedirectResponse("/login?e=1", status_code=303)
    try:
        tok = requests.post("https://discord.com/api/oauth2/token", timeout=15, headers={"Content-Type": "application/x-www-form-urlencoded"},
                            data={"client_id": os.environ["DISCORD_CLIENT_ID"], "client_secret": os.environ["DISCORD_CLIENT_SECRET"], "grant_type": "authorization_code",
                                  "code": code, "redirect_uri": PUBLIC_URL + "/auth/callback"})
        tok.raise_for_status()
        h = {"Authorization": "Bearer " + tok.json()["access_token"]}
        me = requests.get("https://discord.com/api/users/@me", headers=h, timeout=15)
        me.raise_for_status()
        me = me.json()
        guild = os.environ.get("DISCORD_GUILD_ID", "").strip()
        if guild:
            gs = requests.get("https://discord.com/api/users/@me/guilds", headers=h, timeout=15)
            gs.raise_for_status()
            if guild not in {str(g.get("id")) for g in gs.json()}:
                return HTMLResponse(LOGIN_PAGE.replace("__BODY__", "<p>This terminal is for members of the Discord server. Join the server, then sign in again.</p>"), status_code=403)
        did = re.sub(r"[^0-9]", "", str(me["id"]))
        if not did:
            raise ValueError("no id")
        return signed_in("d" + did, str(me.get("global_name") or me.get("username") or "user"))
    except Exception:
        return RedirectResponse("/login?e=1", status_code=303)


@app.get("/auth/dev")
def auth_dev(u: str = ""):
    name = re.sub(r"[^a-z0-9]", "", u.lower())[:30]
    if not (HOSTED and DEV_LOGIN and len(name) >= 1):
        return RedirectResponse("/login?e=1", status_code=303)
    return signed_in("x" + name, u[:40])


@app.get("/auth/logout")
def auth_logout():
    r = RedirectResponse("/login" if HOSTED else "/", status_code=303)
    r.delete_cookie(COOKIE)
    return r


def clean(o):
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [clean(v) for v in o]
    if isinstance(o, (pd.Timestamp, dt.datetime, dt.date)):
        return None if o is pd.NaT else o.isoformat()
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        try:
            o = o.item()
        except Exception:
            pass
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    try:
        if o is pd.NaT or (not isinstance(o, (str, bytes, bool, int, float)) and pd.isna(o)):
            return None
    except Exception:
        pass
    if isinstance(o, (str, bool, int, float)) or o is None:
        return o
    return str(o)


def _came_before(number):
    """Has this very request been here already? When a connection drops before the answer, browsers quietly send a request again, also one that buys something,
    and no page can stop them. So with the direct way on, everything that can change something brings a number of its own, and each number is taken once."""
    with F.ulock("once"):
        f = F.udir() / "once.json"
        try:
            seen = list(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            seen = []
        if number in seen:
            return True
        F.wjson(f, (seen + [number])[-200:])
    return False


def dispatch(name, params, user=None):
    tok, me = S.USER.set(user), threading.get_ident()
    F.RUNNING[me] = False
    try:
        number = params.pop("_once", None)
        try:
            again = bool(user and number) and _came_before(str(number)[:40])
        except OSError:  # it cannot be written down (a full disk): carry on without it
            again = False
        if again:
            return {"error": "ValueError: The connection dropped, so this arrived twice. It was only taken once. Check before you try again.", "lost": 1}
        return _dispatch(name, params)
    finally:
        F.RUNNING.pop(me, None)
        S.USER.reset(tok)


# Errors that a source can cause, among those that are written in plain words for the reader
NO_ANSWER = re.compile(r"^(No (price|listed|option|data|quarterly|annual)|Nothing found|Could not get a price|Yahoo |The source|The SEC data|The CFTC|Many pages|SEC data)")


def _dispatch(name, params):
    name = name.lower()
    fast = params.pop("fast", None)  # "give me the last copy now, I will ask again": only pages that just show market data
    if name == "_help":
        return {"funcs": [{"name": k.upper(), "desc": v["desc"], "usage": v["usage"], "ticker": v["ticker"], "group": v["group"]}
                          for k, v in F.FUNCS.items() if not v.get("hidden")],
                "aliases": {k.upper(): v.upper() for k, v in getattr(F, "FN_ALIAS", {}).items()}}
    f = F.FUNCS.get(name) or F.FUNCS.get(getattr(F, "FN_ALIAS", {}).get(name, ""))
    if not f:
        import difflib
        near = difflib.get_close_matches(name, [k for k, v in F.FUNCS.items() if not v.get("hidden")], n=3, cutoff=0.6)
        hint = (" Did you mean " + " or ".join(n_.upper() for n_ in near) + "?") if near else ""
        return {"error": f"Unknown function {name.upper()}.{hint} Type HELP or press Ctrl+K for every page."}
    box = {}
    atok = S.ASOF.set(box) if hasattr(S, "ASOF") else None
    ftok = S.FAST.set(True) if fast and hasattr(S, "FAST") and name in getattr(F, "FAST_OK", ()) and not (params.get("a") and name in ("wl", "port", "screen", "follow")) else None
    try:
        out = f["fn"](**params)
        if isinstance(out, dict):
            out = dict(out)  # it may be the shared cached copy: never write this request's labels into it
        if name in ("sheet", "gp", "des"):
            F.seen_ticker(params.get("t"))
            if isinstance(out, dict) and not out.get("error"):
                F.warm_next(out.get("ctx") or out.get("t") or params.get("t"))  # the other tabs of this stock, behind the page
        elif name in ("n", "cf", "txt", "diff") and isinstance(out, dict) and not out.get("error"):
            F.warm_next(out.get("ctx") or params.get("t"), "sec")  # the annual report pages sit next to these and take longest
        if name != "tape":  # the price strip also ticks in tabs nobody is looking at
            F.note_visit()
        try:
            F.track(name)
        except Exception:
            pass
        if isinstance(out, dict):
            try:
                out["_mkt"] = 1 if F.market_open() else 0  # stock market really open (weekends, holidays and early closes counted)
                out["_sess"] = F.market_session()
                if name in ("tape", "home2"):
                    out["_clock"] = F.session_clock()
            except Exception:
                pass
        if isinstance(out, dict) and box.get("t"):
            out["_asof"] = int(box["t"])
            if box.get("stale"):
                out["_stale"], out["_down"] = True, F.down_words(name)
        if isinstance(out, dict) and box.get("old"):
            out["_old"] = 1  # a newer copy is on its way: the page asks once more
        return out
    except Exception as e:
        try:
            F.track(name, e)
        except Exception:
            pass
        if HOSTED:
            down = F.down_words(name) if not isinstance(e, (ValueError, RuntimeError)) or NO_ANSWER.match(str(e)) else ""
            if down:
                return {"error": f"RuntimeError: {down} This page needs it. It comes back by itself, try again in a few minutes.", "_down": down}
            if isinstance(e, (ValueError, RuntimeError)):
                return {"error": f"{type(e).__name__}: {str(e)[:400]}"}
            return {"error": "RuntimeError: This page could not load its data just now. The source may be busy. Tap Refresh in a minute. If it keeps happening, tell us with /support."}
        tb = traceback.format_exc(limit=4)
        return {"error": f"{type(e).__name__}: {str(e)[:400]}", "trace": tb[-1200:]}
    finally:
        if ftok is not None:
            S.FAST.reset(ftok)
        if atok is not None:
            S.ASOF.reset(atok)


def _packed(res, zip_ok):
    """The answer as bytes, compressed. Done in the worker thread so big answers never hold up everyone else's."""
    raw = json.dumps(clean(res), ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if zip_ok and len(raw) > 900:
        return gzip.compress(raw, 5, mtime=0), {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"}
    return raw, {}


def _zip_ok(request):
    return "gzip" in request.headers.get("accept-encoding", "").lower()


PASS_FIRST, PASS_ROOM = re.compile(rb'\{"_pass":"([\w=.-]{40,700})"'), 1000


async def _direct_ask(request):
    """(who, what they ask) for a request that came the direct way. The pass is the first thing in the body and is checked before the rest is kept,
    so somebody without one never gets more than one piece of text into this server's memory."""
    buf, sess = bytearray(), None
    async for part in request.stream():
        if sess is None and len(buf) > PASS_ROOM:
            continue  # no good pass where it belongs. Only listen to the end: a browser reads our answer after it has sent everything
        buf += part
        if sess is None:
            m = PASS_FIRST.match(bytes(buf[:PASS_ROOM]))
            sess = read_pass(m[1].decode("ascii")) if m else None
    if sess is None:
        return None, {}
    d = json.loads(buf)
    d.pop("_pass")
    return sess, {k: v for k, v in d.items() if v is not None}


_PAGES = []


async def _in_page_thread(f):
    """Pages have 80 threads of their own (RT_THREADS). Opening the site, signing in and settings use others, so they answer at once even when
    every page is waiting for a slow source."""
    import anyio.to_thread
    if not _PAGES:
        _PAGES.append(anyio.CapacityLimiter(int(os.environ.get("RT_THREADS", "80") or 80)))
    return await anyio.to_thread.run_sync(f, limiter=_PAGES[0])


@app.api_route("/api/fn/{name}", methods=["GET", "POST"])
async def fn(name: str, request: Request):
    if HOSTED and getattr(request.state, "direct", False):
        try:
            sess, params = await _direct_ask(request)
        except ClientDisconnect:  # hung up, or CountBody stopped it
            return JSONResponse(TOO_LONG, status_code=413)
        except (ValueError, RecursionError):
            return JSONResponse({"error": "ValueError: That did not arrive in one piece. Try again."}, status_code=400)
        if sess and _too_fast(sess, _peer(request)):
            return JSONResponse(SLOW_DOWN)
        if sess and name == "_line":  # the page asks whether this way works, nothing else
            return {"ok": 1}
    else:
        params = dict(request.query_params)
        if request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict):
                    params.update({k: v for k, v in body.items() if v is not None})
            except Exception:
                pass
        sess = getattr(request.state, "user", None) if HOSTED else None
    if HOSTED and not sess:  # whatever happened at the door: without a person no page runs, or it would write into the folder everybody shares
        return JSONResponse(SIGN_IN, status_code=401)
    u_, z_ = sess["u"] if sess else None, _zip_ok(request)
    async with _lane(u_) if u_ else contextlib.nullcontext(True) as room:
        if not room:
            return JSONResponse(SLOW_DOWN)
        raw, h_ = await _in_page_thread(lambda: _packed(dispatch(name, params, u_), z_))
    return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store", **h_})


@app.get("/api/boot")
def boot(request: Request, h: str = ""):
    """What the page needs before it can draw, in one answer: the list of pages (only if the browser's copy is out of date),
    this person's settings, their name, and the version."""
    sess = (getattr(request.state, "user", None) or {}) if HOSTED else {}
    help_ = _dispatch("_help", {})
    hv = hashlib.sha1((json.dumps(help_, sort_keys=True) + repr(sorted(getattr(F, "FAST_OK", ())))).encode()).hexdigest()[:12]
    out = {"v": F.app_version(), "h": hv, "prefs": prefs_get(request), "name": sess.get("n", ""),
           "me": hmac.new(_key(), b"me:" + sess["u"].encode(), hashlib.sha256).hexdigest()[:10] if sess.get("u") else "local",
           "news": (getattr(F, "CHANGELOG", None) or [[""]])[0][0]}
    ai = F.ai_boot(sess.get("u")) if getattr(F, "ai_boot", None) else None  # nothing for people who may not see the AI reader
    if ai:
        out["ai"] = ai
    if h != hv:
        out["help"] = {**help_, "fast": sorted(x.upper() for x in getattr(F, "FAST_OK", ()))}
    if DIRECT and sess.get("u"):
        out["direct"] = make_pass(sess)
    raw, hd = _packed(out, _zip_ok(request))
    return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store", **hd})


@app.get("/api/_reload")
def reload_functions(request: Request):
    if HOSTED and (getattr(request.state, "user", None) or {}).get("u") not in ADMINS:
        return JSONResponse({"reloaded": False, "error": "Admins only."}, status_code=403)
    try:
        importlib.reload(rt_config)
        importlib.reload(F)
        return {"reloaded": True, "functions": sorted(F.FUNCS)}
    except Exception as e:
        return JSONResponse({"reloaded": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]})


@app.get("/api/_status")
def status(request: Request):
    out = {"openbb_ready": S.OBB["ready"], "openbb_enabled": S.OBB["enabled"], "cache_items": len(S.CACHE)}
    sess = getattr(request.state, "user", None) or {}
    if sess.get("u") in ADMINS:  # owner only: which visitor address the server sees, for the sign-up limits
        out["client_ip"] = _client_ip(request)
        out["ip_headers"] = {h: request.headers.get(h) for h in ("x-vercel-forwarded-for", "x-real-ip", "x-forwarded-for", "fly-client-ip", "tailscale-funnel-request")}
        out["peer"] = request.client.host if request.client else None
    return out


def _watcher_loop():
    while True:
        try:
            F.check_alerts_once()
            F.beat()
        except Exception as e:
            try:
                F.loop_log("watcher", e)
            except Exception:
                pass
        time.sleep(60)


def preload_openbb():
    try:
        from openbb import obb  # noqa: F401
        S.OBB["ready"] = True
    except Exception:
        S.OBB["enabled"] = False


_WATCH_LOCK = []


def _i_am_watcher():
    """With several workers, only the one holding this lock runs alerts, digests and cache warming (no duplicate pushes)."""
    try:
        import fcntl
    except ImportError:
        return True
    f = open(ROOT / "data" / "watcher.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _WATCH_LOCK.append(f)  # keep it open (and locked) for the life of this worker
    return True


def _jobs_separate():
    """Hosted on Linux: run background jobs in their own process (jobs.py) so they never slow page loads.
    Set RT_JOBS=inline to run them inside this worker instead, the old way."""
    if not HOSTED or os.environ.get("RT_JOBS", "").strip().lower() == "inline":
        return False
    try:
        import fcntl  # noqa: F401
    except ImportError:
        return False
    return (ROOT / "jobs.py").exists()


def _run_jobs_process():
    import subprocess
    import sys as _sys
    while True:
        t0 = time.time()
        try:
            p = subprocess.Popen([_sys.executable, str(ROOT / "jobs.py")], cwd=str(ROOT))
            while True:
                try:
                    p.wait(20)
                    break
                except subprocess.TimeoutExpired:
                    why = F.jobs_stuck() if time.time() - t0 > F.JOBS_HANG else ""
                    if why:
                        F.jobs_kill(why)
            if time.time() - t0 < 60 and F.jobs_stuck():  # ours could not start because an old one holds the lock, and that one hangs
                F.jobs_kill(F.jobs_stuck())
        except Exception as e:
            try:
                F.loop_log("jobs-start", e)
            except Exception:
                pass
        time.sleep(10 if time.time() - t0 > 60 else 60)  # quick exit = another copy holds the lock; wait longer


def watcher():
    while not _i_am_watcher():  # another worker has it; take over if that worker dies
        time.sleep(30)
    if _jobs_separate():
        _run_jobs_process()
    else:
        _watcher_loop()


@app.on_event("startup")
def _start():
    (ROOT / "data").mkdir(exist_ok=True)
    if HOSTED:
        try:  # made by an older version, readable by everybody on the machine
            os.chmod(ROOT / "data", 0o700)
        except OSError:
            pass
    try:
        import anyio.to_thread
        anyio.to_thread.current_default_thread_limiter().total_tokens = int(os.environ.get("RT_THREADS", "80") or 80)
    except Exception:
        pass
    threading.Thread(target=watcher, daemon=True).start()
    # OpenBB takes about 750 MB of memory per process and up to a minute of work to load. The hosted site gets the same prices from Yahoo
    # directly, so it stays out there (RT_OPENBB=on in settings.txt brings it back).
    if not HOSTED or os.environ.get("RT_OPENBB", "").strip().lower() == "on":
        threading.Thread(target=preload_openbb, daemon=True).start()
    else:
        S.OBB["enabled"] = False


@app.get("/manifest.json")
def manifest():
    return FileResponse(ROOT / "static" / "manifest.json", media_type="application/manifest+json", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/sw.js")
def service_worker():
    """Shows alerts that come in while the site is closed. Never kept long, so a fix reaches every device."""
    return FileResponse(ROOT / "static" / "sw.js", media_type="text/javascript; charset=utf-8", headers={"Cache-Control": "no-cache"})


@app.get("/icon-{size}.png")
def icon(size: int):
    f = ROOT / "static" / f"icon-{512 if size > 180 else 180}.png"
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/apple-touch-icon.png")
@app.get("/apple-touch-icon-precomposed.png")
def touch_icon():
    return FileResponse(ROOT / "static" / "icon-180.png", media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


# Posts of an account on X. Their script never runs on a page of a member: it gets this empty page at the server's own address, which the site shows in a frame.
# Asked for at the site's address it loads nothing, because there it could act as whoever is signed in.
@app.get("/embed/x")
def embed_x(u: str = "", t: str = ""):
    if not DIRECT or not re.fullmatch(r"[A-Za-z0-9_]{1,15}", u):
        return Response(status_code=404)
    n = secrets.token_urlsafe(12)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Posts of @{u} on X</title>
<style>body{{margin:0;font:14px/1.5 system-ui,sans-serif;color:{'#444' if t == 'light' else '#a3acc2'}}}p{{padding:16px;margin:0}}</style></head><body>
<a class="twitter-timeline" data-theme="{'light' if t == 'light' else 'dark'}" data-height="560" data-dnt="true" data-chrome="noheader nofooter transparent" href="https://twitter.com/{u}"></a><p id="w">Asking X for the posts of @{u}. X often shows them only to people who are signed in there.</p>
<script nonce="{n}">if(location.origin==={json.dumps(DIRECT)}){{const s=document.createElement('script');s.src='https://platform.twitter.com/widgets.js';s.async=true;s.onload=()=>window.twttr&&twttr.ready&&twttr.ready(t=>t.events.bind('rendered',()=>document.getElementById('w').remove()));document.head.appendChild(s);}}</script></body></html>"""
    x = "https://platform.twitter.com https://syndication.twitter.com https://cdn.syndication.twimg.com https://platform.x.com"
    csp = (f"default-src 'none'; script-src 'nonce-{n}' {x}; style-src 'unsafe-inline' {x}; img-src data: {x} https://pbs.twimg.com https://abs.twimg.com; frame-src {x}; connect-src {x}; "
           f"base-uri 'none'; form-action 'none'; frame-ancestors {SITE}")
    return HTMLResponse(page, headers={"Content-Security-Policy": csp, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/preview")
def preview(q: str = "", w: int = 390, h: int = 780):
    from fastapi.responses import HTMLResponse
    from urllib.parse import quote
    src = "/" + (("?q=" + quote(q)) if q else "")
    return HTMLResponse(f'<body style="margin:0;background:#333;display:flex;gap:16px;justify-content:center;padding:10px">'
                        f'<iframe src="{src}" style="width:{w}px;height:{h}px;border:0;border-radius:18px"></iframe></body>')


# bye(): not signed in, so go to the sign-in page. If the visitor keeps being sent back and forth (a page copy from before a settings
# change, or a browser that refuses cookies), it asks the server itself, and after that it stops: one open tab must never circle forever.
# Only a 401 from the site itself counts. One from the direct address just means the page needs a new pass (see WAY in index.html).
HOSTED_JS = """<script>window.RT_HOSTED=true;window.RT_DISCORD=__DISCORD__;window.RT_OPEN=__OPEN__;window.RT_V="__V__";(function(){
function bye(){if(window.RT_BYE)return;window.RT_BYE=1;try{localStorage.removeItem('rt_in');}catch(e){}
var now=Date.now(),L=null;try{L=JSON.parse(sessionStorage.getItem('rt_bounce')||'[]');}catch(e){try{L=JSON.parse(window.name||'[]');}catch(x){}}
if(!Array.isArray(L))L=[];L=L.filter(function(x){return now-x<60000;});L.push(now);var s=JSON.stringify(L);try{sessionStorage.setItem('rt_bounce',s);}catch(e){window.name=s;}
if(L.length<3){location.href='/login';return;}if(L.length<5){location.replace('/?v='+now);return;}
var show=function(){document.body.innerHTML='<div style="max-width:340px;margin:30vh auto 0;padding:0 20px;font:16px/1.5 system-ui,sans-serif;text-align:center;color:#ececec">You are not signed in, and opening the sign-in page did not work. Check that this browser allows cookies for this site.<br><br><a href="/login" style="color:#ffb000">Try again</a></div>';};
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',show);else show();}
var f=window.fetch;window.fetch=async function(){var r=await f.apply(this,arguments);if(r.status===401&&(!r.url||r.url.indexOf(location.origin+'/')===0))bye();return r;};document.addEventListener('DOMContentLoaded',function(){(window.RT_BOOT||Promise.resolve(null)).then(function(b){var n=(b&&b.name)||'',a=document.createElement('a');a.id='acct';a.href='/auth/logout';
a.textContent=n?n+' \u00b7 sign out':'Use on another device';if(!n)a.href='/auth/link';a.style.cssText='position:fixed;right:10px;bottom:6px;font:11px system-ui,sans-serif;color:#8a8f98;z-index:60;text-decoration:none;background:rgba(0,0,0,.45);padding:2px 6px;border-radius:4px';
document.body.appendChild(a);});});})();</script>"""
# The computer layout lives in its own files, so phones never download it. Their address carries a fingerprint of what is in them,
# so browsers and Vercel may keep them for a year: a new version simply has a new address.
_D2 = {}


def _d2_file(name):
    f = ROOT / "static" / name
    key, hit = f.stat().st_mtime_ns, _D2.get(name)
    if hit is None or hit["key"] != key:
        raw = f.read_bytes()
        hit = _D2[name] = {"key": key, "raw": raw, "gz": b"" if name.endswith(".woff2") else gzip.compress(raw, 6, mtime=0), "tag": hashlib.sha1(raw).hexdigest()[:12]}
    return hit


def _d2_send(request, name, kind):
    d = _d2_file(name)
    h = {"Vary": "Accept-Encoding", "ETag": f'"{d["tag"]}"'}
    if request.query_params.get("h") == d["tag"]:
        h["Cache-Control"] = "public, max-age=31536000, immutable"
        h["Vercel-CDN-Cache-Control"] = "public, s-maxage=31536000"  # the address changes with the content, so the edge may keep it
    else:
        h["Cache-Control"] = "public, max-age=60"  # asked for by an older address: never let that stick
    if d["tag"] in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=h)
    if d["gz"] and _zip_ok(request):
        return Response(d["gz"], media_type=kind, headers={**h, "Content-Encoding": "gzip"})
    return Response(d["raw"], media_type=kind, headers=h)


@app.get("/d2.js")
async def d2_js(request: Request):
    return _d2_send(request, "d2.js", "text/javascript; charset=utf-8")


@app.get("/d2.css")
async def d2_css(request: Request):
    return _d2_send(request, "d2.css", "text/css; charset=utf-8")


# Pages with a look of their own: static/x/NAME.js, only fetched when somebody opens one (see XPAGE in index.html).
def _x_files():
    d = ROOT / "static" / "x"
    return sorted(p.stem for p in d.glob("*.js")) if d.is_dir() else []


@app.get("/x/{name}.js")
async def x_js(name: str, request: Request):
    if name not in _x_files():
        return Response(status_code=404)
    return _d2_send(request, f"x/{name}.js", "text/javascript; charset=utf-8")


@app.get("/inter.woff2")
async def inter_font(request: Request):
    return _d2_send(request, "inter.woff2", "font/woff2")


_PAGE = None
EDGE_CACHE = os.environ.get("RT_EDGE_CACHE", "").strip().lower() != "off"


def _page():
    """The page is the same for everyone (names and settings come from /api/boot), so it is prepared and compressed once."""
    global _PAGE
    f, v = ROOT / "static" / "index.html", F.app_version()
    js_, css_, font_ = (_d2_file(x)["tag"] for x in ("d2.js", "d2.css", "inter.woff2"))
    xs_ = json.dumps({n: _d2_file(f"x/{n}.js")["tag"] for n in _x_files()}, separators=(",", ":"))
    key, p_ = (f.stat().st_mtime_ns, v, js_, css_, font_, xs_), _PAGE
    if p_ is None or p_["key"] != key:
        js = HOSTED_JS.replace("__DISCORD__", "true" if DISCORD_HOOK else "false").replace("__OPEN__", "true" if OPEN_LOGIN else "false").replace("__V__", re.sub(r"[^\w.]", "", v)) if HOSTED else ""
        raw = f.read_text(encoding="utf-8").replace("__D2JS__", js_).replace("__D2CSS__", css_).replace("__INTER__", font_).replace("__XFILES__", xs_).replace("<head>", "<head>" + js, 1).encode("utf-8")
        p_ = _PAGE = {"key": key, "raw": raw, "gz": gzip.compress(raw, 6, mtime=0), "tag": hashlib.sha1(raw).hexdigest()[:20]}
    return p_


@app.get("/")
async def index(request: Request):
    p_ = _page()
    raw, gz, tag = p_["raw"], p_["gz"], p_["tag"]
    h = {"ETag": f'"{tag}"', "Vary": "Accept-Encoding"}
    if not HOSTED:
        h["Cache-Control"] = "no-cache"
    elif getattr(request.state, "fresh", False):
        h = {"Cache-Control": "no-store"}  # first visit in open mode: this answer sets their cookie
    elif OPEN_LOGIN or not EDGE_CACHE:
        h["Cache-Control"] = "private, no-cache"
    else:
        # Nothing personal in it, so Vercel may keep a copy close to the visitor. An old copy fixes itself: the page compares
        # its version with /api/boot and reloads once. Signed-out people are sent to /login by the first 401.
        h["Cache-Control"] = "public, max-age=0, must-revalidate"
        h["Vercel-CDN-Cache-Control"] = "public, s-maxage=60, stale-while-revalidate=86400"
    if "ETag" in h and tag in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=h)
    if _zip_ok(request):
        return Response(gz, media_type="text/html; charset=utf-8", headers={**h, "Content-Encoding": "gzip"})
    return Response(raw, media_type="text/html; charset=utf-8", headers=h)


if __name__ == "__main__":
    import uvicorn, webbrowser
    host, port = os.environ.get("RT_HOST", "127.0.0.1").strip() or "127.0.0.1", int(os.environ.get("RT_PORT", "8765") or 8765)
    if HOSTED:
        print(f"Research Terminal (hosted mode) on http://{host}:{port}  public address: {PUBLIC_URL or 'PUBLIC_URL not set'}", flush=True)
        if os.environ.get("DIRECT_URL", "").strip():
            print(f"Data straight from: {DIRECT}" if DIRECT else "DIRECT_URL is not used: it has to look like https://name.example, without a path, and differ from PUBLIC_URL", flush=True)
    else:
        threading.Timer(2.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
        print(f"Research Terminal running at http://127.0.0.1:{port}  (close this window to stop)", flush=True)
    workers = int(os.environ.get("RT_WORKERS", "1") or 1) if HOSTED else 1
    if workers > 1:
        # several processes so the site can use more than one CPU core; each keeps its own cache
        uvicorn.run("server:app", host=host, port=port, log_level="warning", proxy_headers=True, forwarded_allow_ips="127.0.0.1",
                    workers=workers, backlog=2048, timeout_keep_alive=10, timeout_graceful_shutdown=5)
    else:
        uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=True, forwarded_allow_ips="127.0.0.1", backlog=2048, timeout_graceful_shutdown=5)
