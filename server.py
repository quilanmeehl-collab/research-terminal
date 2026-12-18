"""Research terminal: thin web server. All functions live in rt_functions.py (hot reloadable).
Personal install: run start_terminal.bat, then open http://127.0.0.1:8765
Hosted for many users: set RT_MODE=hosted in settings.txt (see HOSTING.md). Each signed-in user gets their own data folder.
"""
import importlib, threading, time, math, datetime as dt, pathlib, traceback
import os, re, json, hmac, hashlib, base64, secrets, collections
from urllib.parse import urlencode
import pandas as pd
import requests
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

import rt_config
import rt_state as S
import rt_functions as F

ROOT = pathlib.Path(__file__).resolve().parent
rt_config.load_env()
app = FastAPI(title="Research Terminal")

# ------------------------------------------------------------------ hosted mode: sign-in, sessions, per-user limits
HOSTED = os.environ.get("RT_MODE", "").strip().lower() == "hosted"
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
DEV_LOGIN = os.environ.get("RT_DEV_LOGIN", "").strip() == "1"
LOGIN_MODE = os.environ.get("RT_LOGIN", "").strip().lower() or "open"  # open (no sign-in) | local (username + password, stored here) | supabase | discord
OPEN_LOGIN = LOGIN_MODE not in ("discord", "supabase", "local")
SUPA_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPA_KEY = os.environ.get("SUPABASE_KEY", "").strip()  # the publishable (anon) key, safe to show in a browser
ADMINS = {x.strip() for x in os.environ.get("RT_ADMIN", "").split(",") if x.strip()}
RATE = int(os.environ.get("RT_RATE_PER_MIN", "90") or 90)
COOKIE, MAX_AGE = "rt_s", 30 * 86400
HITS = collections.defaultdict(collections.deque)


def _key():
    f = ROOT / "data" / "session.key"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(secrets.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip().encode()


def make_session(uid, name):
    body = base64.urlsafe_b64encode(json.dumps({"u": uid, "n": name[:40], "e": int(time.time()) + MAX_AGE}).encode()).decode()
    return body + "." + hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()


def read_session(request):
    raw = request.cookies.get(COOKIE, "")
    body, _, sig = raw.rpartition(".")
    if not body or not hmac.compare_digest(sig, hmac.new(_key(), body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        d = json.loads(base64.urlsafe_b64decode(body.encode()))
        if d["e"] < time.time() or not re.fullmatch(r"[a-z0-9]{2,40}", d["u"]):
            return None
        return d
    except Exception:
        return None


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


def signed_in(uid, name):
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
    f.write_text(json.dumps(prof), encoding="utf-8")
    r = RedirectResponse("/", status_code=303)
    r.set_cookie(COOKIE, make_session(uid, name), max_age=MAX_AGE, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    return r


OPEN_PATHS = ("/login", "/auth/", "/manifest.json", "/icon-", "/apple-touch-icon", "/favicon")


@app.middleware("http")
async def gate(request: Request, call_next):
    if not HOSTED:
        return await call_next(request)
    path = request.url.path
    sess = read_session(request)
    fresh = None
    if sess is None and OPEN_LOGIN and request.method == "GET" and not path.startswith("/api/") and not path.startswith(OPEN_PATHS):
        fresh = "a" + secrets.token_hex(12)
        sess = {"u": fresh, "n": ""}
    request.state.user = sess
    if sess is None and not path.startswith(OPEN_PATHS):
        if path.startswith("/api/"):
            return JSONResponse({"error": "Please sign in again.", "login": True}, status_code=401)
        return RedirectResponse("/login", status_code=303)
    if sess and path.startswith("/api/fn/"):
        if request.method != "POST" and not path.endswith("/_help"):
            return JSONResponse({"error": "Use POST."}, status_code=405)
        ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?")
        if not allow(sess["u"]) or (OPEN_LOGIN and not allow("ip:" + ip[:60], RATE * 3)):
            return JSONResponse({"error": "ValueError: Slow down a little. Too many requests in the last minute, try again shortly."})
    resp = await call_next(request)
    if fresh:
        resp.set_cookie(COOKIE, make_session(fresh, ""), max_age=MAX_AGE, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    return resp


def link_code(uid):
    return uid + "-" + hmac.new(_key(), b"link:" + uid.encode(), hashlib.sha256).hexdigest()[:24]


@app.get("/auth/link")
def auth_link(request: Request):
    sess = read_session(request) if HOSTED else None
    if not sess:
        return RedirectResponse("/", status_code=303)
    url = (PUBLIC_URL or str(request.base_url).rstrip("/")) + "/auth/k/" + link_code(sess["u"])
    body = ('<p>Your portfolio, watchlist, notes and alerts are saved to this browser. To use the same account on your phone or another computer, open this private link there:</p>'
            f'<input readonly value="{url}" onclick="this.select()"><small>Keep it private. Anyone with this link can open your account.</small><a class="b" href="/">Back to the terminal</a>')
    return HTMLResponse(LOGIN_PAGE.replace("__BODY__", body), headers={"Cache-Control": "no-store"})


@app.get("/auth/k/{code}")
def auth_key(code: str):
    uid, _, sig = code.rpartition("-")
    if not HOSTED or not re.fullmatch(r"[a-z0-9]{2,40}", uid or "") or not hmac.compare_digest(code, link_code(uid)) or not (ROOT / "data" / "users" / uid).exists():
        return RedirectResponse("/", status_code=303)
    r = RedirectResponse("/", status_code=303)
    r.set_cookie(COOKIE, make_session(uid, ""), max_age=MAX_AGE, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https"))
    return r


LOGIN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Research Terminal</title><link rel="apple-touch-icon" href="/apple-touch-icon.png"><link rel="manifest" href="/manifest.json">
<style>body{margin:0;background:#0b0d10;color:#e6e6e6;font:15px system-ui,sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center}
.c{max-width:360px;padding:28px;text-align:center}h1{font-size:22px;margin:0 0 6px;color:#ffb000;letter-spacing:.5px}p{color:#9aa0a6;line-height:1.5}
a.b,button{display:block;width:100%;box-sizing:border-box;margin:18px 0 8px;padding:13px;border-radius:8px;border:0;background:#5865f2;color:#fff;font:600 15px system-ui;text-decoration:none;cursor:pointer}
input{width:100%;box-sizing:border-box;padding:11px;border-radius:8px;border:1px solid #333;background:#14171c;color:#e6e6e6;font:15px system-ui}
small{color:#6b7280;display:block;margin-top:18px;line-height:1.5}</style></head><body><div class="c">
<h1>RESEARCH TERMINAL</h1><p>Charts, financials, valuation, filings, screens and price alerts. Free.</p>__BODY__
<small>Your portfolio, watchlist, notes and alerts are private to your account.<br>Not financial advice. Free data can be delayed or wrong.</small></div></body></html>"""


@app.get("/login")
def login(request: Request, e: str = ""):
    if not HOSTED or (OPEN_LOGIN and not DEV_LOGIN) or read_session(request):
        return RedirectResponse("/", status_code=303)
    body = ""
    if e:
        body += '<p style="color:#ff7b72">Sign-in did not finish. Please try again.</p>'
    if LOGIN_MODE == "local":
        body += LOCAL_FORM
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
ACC_LOCK = threading.Lock()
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


def _accounts():
    try:
        return json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_accounts(a):
    ACCOUNTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = ACCOUNTS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(a), encoding="utf-8")
    os.replace(tmp, ACCOUNTS_FILE)


def _new_code():
    return "-".join("".join(secrets.choice(CODE_CHARS) for _ in range(4)) for _ in range(4))


def _norm_code(c):
    return re.sub(r"[^A-Z0-9]", "", str(c).upper())


def _client_ip(request):
    return (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "?"))[:60]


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
    if not allow("auth:" + ip, 30) or not allow("authu:" + name[:20], 12):
        return JSONResponse({"error": "Too many tries. Wait a minute and try again."}, status_code=429)
    if not re.fullmatch(r"[a-z0-9_]{3,20}", name):
        return JSONResponse({"error": "Username: 3 to 20 letters, numbers or underscores."}, status_code=400)
    if action in ("signup", "reset") and not (8 <= len(pw) <= 200):
        return JSONResponse({"error": "Password needs at least 8 characters."}, status_code=400)

    def work():
        with ACC_LOCK:
            acc = _accounts()
            u = acc.get(name)
            if action == "signup":
                if u:
                    return {"error": "That username is taken."}, 409
                if not allow("signup:" + ip, 6, 3600):
                    return {"error": "Too many new accounts from this connection. Try again later."}, 429
                code, salt = _new_code(), secrets.token_hex(16)
                u = {"uid": "u" + secrets.token_hex(10), "salt": salt, "pw": _hash(pw, salt), "rc": _hash(_norm_code(code), salt), "created": dt.datetime.now().isoformat(timespec="seconds")}
                acc[name] = u
                _save_accounts(acc)
                return {"ok": True, "uid": u["uid"], "code": code}, 200
            if action == "signin":
                if not u or not _check(pw, u["salt"], u["pw"]):
                    return {"error": "Wrong username or password."}, 401
                return {"ok": True, "uid": u["uid"]}, 200
            if action == "reset":
                if not u or not _check(_norm_code(d.get("code", "")), u["salt"], u["rc"]):
                    return {"error": "That username and recovery code do not match."}, 401
                code, salt = _new_code(), secrets.token_hex(16)
                u.update({"salt": salt, "pw": _hash(pw, salt), "rc": _hash(_norm_code(code), salt)})
                _save_accounts(acc)
                return {"ok": True, "uid": u["uid"], "code": code}, 200
            return {"error": "Unknown action."}, 400
    out, status = await run_in_threadpool(work)
    if not out.get("ok"):
        return JSONResponse(out, status_code=status)
    r = signed_in(out["uid"], name)
    r.status_code = 200
    r.body = json.dumps({"ok": True, "code": out.get("code")}).encode()
    r.headers["content-type"] = "application/json"
    r.headers["content-length"] = str(len(r.body))
    if "location" in r.headers:
        del r.headers["location"]
    return r


LOCAL_FORM = """<div id="msg" style="min-height:22px;color:#ffb000;margin:10px 0"></div>
<div id="forms"><form onsubmit="return go(event,'signin')"><input id="un" placeholder="Username" autocomplete="username" autocapitalize="none" required>
<input id="pw" type="password" placeholder="Password (8+ characters)" autocomplete="current-password" required style="margin-top:8px">
<input id="rc" placeholder="Recovery code" autocapitalize="characters" style="margin-top:8px;display:none">
<button id="b1">Sign in</button></form>
<button id="b2" style="background:#14171c;border:1px solid #333;margin-top:0" onclick="go(event,'signup')">Create account</button>
<a href="#" id="fg" onclick="return forgot(event)" style="color:#8a8f98;font-size:13px">Forgot password?</a></div>
<div id="done" style="display:none"><p>Account ready. Save this recovery code somewhere safe. It is the only way to reset your password, and it is shown once.</p>
<input id="code" readonly onclick="this.select()" style="text-align:center;font:600 17px ui-monospace,monospace;letter-spacing:1px"><a class="b" href="/">I saved it, open the terminal</a></div>
<script>
const $=i=>document.getElementById(i);let resetMode=false;function say(t){$('msg').textContent=t;}
function forgot(e){e.preventDefault();resetMode=true;$('rc').style.display='block';$('pw').placeholder='New password (8+ characters)';$('b1').textContent='Reset password';$('b2').style.display='none';$('fg').style.display='none';say('Enter your username, your recovery code and a new password.');return false;}
async function go(e,mode){e.preventDefault();if(resetMode)mode='reset';const body={username:$('un').value.trim(),password:$('pw').value,code:$('rc').value};
 if(!body.username||body.password.length<8){say('Enter a username and a password of 8+ characters.');return false;}
 say('Working...');
 try{const r=await fetch('/auth/local/'+mode,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const d=await r.json().catch(()=>({}));
  if(!r.ok||!d.ok){say(d.error||'That did not work. Try again.');return false;}
  if(d.code){say('');$('forms').style.display='none';$('code').value=d.code;$('done').style.display='block';}else{location.href='/';}
 }catch(x){say('Could not reach the server. Try again.');}
 return false;}
</script>"""


SUPA_FORM = """<div id="msg" style="min-height:22px;color:#ffb000;margin:10px 0"></div>
<form id="f" onsubmit="return go(event,'in')"><input id="em" type="email" placeholder="Email" autocomplete="email" required>
<input id="pw" type="password" placeholder="Password (8+ characters)" autocomplete="current-password" minlength="8" required style="margin-top:8px">
<button id="b1">Sign in</button></form>
<button id="b2" style="background:#14171c;border:1px solid #333;margin-top:0" onclick="go(event,'up')">Create account</button>
<a href="#" id="fg" onclick="go(event,'forgot')" style="color:#8a8f98;font-size:13px">Forgot password?</a>
<script>
const U=__URL__,K=__KEY__,H={'apikey':K,'Content-Type':'application/json'};const $=i=>document.getElementById(i);
function say(t){$('msg').textContent=t;}
async function finish(tok){const r=await fetch('/auth/supabase',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:tok})});
 if(r.ok){location.href='/';}else{say('Sign-in did not finish. Try again.');}}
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


def dispatch(name, params, user=None):
    tok = S.USER.set(user)
    try:
        return _dispatch(name, params)
    finally:
        S.USER.reset(tok)


def _dispatch(name, params):
    name = name.lower()
    if name == "_help":
        return {"funcs": [{"name": k.upper(), "desc": v["desc"], "usage": v["usage"], "ticker": v["ticker"], "group": v["group"]}
                          for k, v in F.FUNCS.items() if not v.get("hidden")]}
    f = F.FUNCS.get(name)
    if not f:
        return {"error": f"Unknown function {name.upper()}. Type HELP."}
    try:
        out = f["fn"](**params)
        try:
            F.track(name)
        except Exception:
            pass
        return out
    except Exception as e:
        try:
            F.track(name, e)
        except Exception:
            pass
        tb = traceback.format_exc(limit=4)
        return {"error": f"{type(e).__name__}: {str(e)[:400]}", "trace": tb[-1200:]}


@app.api_route("/api/fn/{name}", methods=["GET", "POST"])
async def fn(name: str, request: Request):
    params = dict(request.query_params)
    if request.method == "POST":
        try:
            body = await request.json()
            if isinstance(body, dict):
                params.update({k: v for k, v in body.items() if v is not None})
        except Exception:
            pass
    sess = getattr(request.state, "user", None) if HOSTED else None
    res = await run_in_threadpool(dispatch, name, params, sess["u"] if sess else None)
    return JSONResponse(clean(res), headers={"Cache-Control": "no-store"})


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
def status():
    return {"openbb_ready": S.OBB["ready"], "openbb_enabled": S.OBB["enabled"], "cache_items": len(S.CACHE)}


def watcher():
    while True:
        try:
            F.check_alerts_once()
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


@app.on_event("startup")
def _start():
    threading.Thread(target=watcher, daemon=True).start()
    threading.Thread(target=preload_openbb, daemon=True).start()


@app.get("/manifest.json")
def manifest():
    return FileResponse(ROOT / "static" / "manifest.json", media_type="application/manifest+json")


@app.get("/icon-{size}.png")
def icon(size: int):
    f = ROOT / "static" / f"icon-{512 if size > 180 else 180}.png"
    return FileResponse(f, media_type="image/png")


@app.get("/apple-touch-icon.png")
@app.get("/apple-touch-icon-precomposed.png")
def touch_icon():
    return FileResponse(ROOT / "static" / "icon-180.png", media_type="image/png")


@app.get("/preview")
def preview(q: str = "", w: int = 390, h: int = 780):
    from fastapi.responses import HTMLResponse
    from urllib.parse import quote
    src = "/" + (("?q=" + quote(q)) if q else "")
    return HTMLResponse(f'<body style="margin:0;background:#333;display:flex;gap:16px;justify-content:center;padding:10px">'
                        f'<iframe src="{src}" style="width:{w}px;height:{h}px;border:0;border-radius:18px"></iframe></body>')


HOSTED_JS = """<script>window.RT_HOSTED=true;(function(){var f=window.fetch;window.fetch=async function(){var r=await f.apply(this,arguments);
if(r.status===401){location.href='/login';}return r;};document.addEventListener('DOMContentLoaded',function(){var a=document.createElement('a');a.href='/auth/logout';
a.textContent=__NAME__?__NAME__+' \u00b7 sign out':'Use on another device';if(!__NAME__)a.href='/auth/link';a.style.cssText='position:fixed;right:10px;bottom:6px;font:11px system-ui,sans-serif;color:#8a8f98;z-index:60;text-decoration:none;background:rgba(0,0,0,.45);padding:2px 6px;border-radius:4px';
document.body.appendChild(a);});})();</script>"""


@app.get("/")
def index(request: Request):
    f = ROOT / "static" / "index.html"
    if not HOSTED:
        return FileResponse(f, headers={"Cache-Control": "no-store"})
    name = json.dumps((getattr(request.state, "user", None) or {}).get("n", "")).replace("<", "\\u003c")
    html = f.read_text(encoding="utf-8").replace("<head>", "<head>" + HOSTED_JS.replace("__NAME__", name), 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import uvicorn, webbrowser
    host, port = os.environ.get("RT_HOST", "127.0.0.1").strip() or "127.0.0.1", int(os.environ.get("RT_PORT", "8765") or 8765)
    if HOSTED:
        print(f"Research Terminal (hosted mode) on http://{host}:{port}  public address: {PUBLIC_URL or 'PUBLIC_URL not set'}", flush=True)
    else:
        threading.Timer(2.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
        print(f"Research Terminal running at http://127.0.0.1:{port}  (close this window to stop)", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=True, forwarded_allow_ips="127.0.0.1")
