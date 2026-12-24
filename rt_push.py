"""Alerts straight to a phone or computer, without another app (Web Push: RFC 8030, 8291 and 8292).

The browser gives us an address at its own maker (Google, Apple, Mozilla or Microsoft) and a key. We lock the text with that key and hand it
over; the maker brings it to the device and cannot read it. No account, no cost. The site signs with its own key, made once in data/push_key.pem.
An iPhone only allows this for a site on the Home Screen, the page says how.

Each person's devices are in their own folder (push.json). data/push_owner.json remembers which account a device belongs to, by a hash of its
address only, so two people who sign in on the same phone never get each other's alerts."""
import base64
import hashlib
import json
import os
import time
from urllib.parse import urlsplit

import requests

import rt_functions as F

MOST = 6                # devices for one person
MAKERS = ("fcm.googleapis.com", "jmt17.google.com", "updates.push.services.mozilla.com", "web.push.apple.com")
MAKER_ENDS = (".push.apple.com", ".push.services.mozilla.com", ".notify.windows.com")
_KEY = {}


def un64(s):
    s = str(s)
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


# ------------------------------------------------------------------ keys and envelopes
def _point(key):
    from cryptography.hazmat.primitives import serialization as s
    return key.public_key().public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint)


def site_key():
    """(private key, public key as text). Made the first time anybody asks. If the file were lost, every device would have to turn alerts on again."""
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric import ec
    f = F.DATA / "push_key.pem"
    if _KEY.get("at") != (f.stat().st_mtime_ns if f.exists() else None) or not _KEY:
        with F.glock("push_key"):
            if not f.exists():
                pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption())
                t = f.with_suffix(".new")
                fd = os.open(t, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(pem)
                os.replace(t, f)
            k = s.load_pem_private_key(f.read_bytes(), None)
            _KEY.update(k=k, pub=b64(_point(k)), at=f.stat().st_mtime_ns)
    return _KEY["k"], _KEY["pub"]


def _hkdf(salt, secret, info, n):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(secret)


def seal(text, p256dh, auth, salt=None, own=None):
    """The text, locked for one device. Only that device can open it (RFC 8291)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    own, salt = own or ec.generate_private_key(ec.SECP256R1()), salt or os.urandom(16)
    pub = _point(own)
    secret = _hkdf(auth, own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh)), b"WebPush: info\0" + p256dh + pub, 32)
    key, nonce = _hkdf(salt, secret, b"Content-Encoding: aes128gcm\0", 16), _hkdf(salt, secret, b"Content-Encoding: nonce\0", 12)
    return salt + (4096).to_bytes(4, "big") + bytes([len(pub)]) + pub + AESGCM(key).encrypt(nonce, text + b"\x02", None)


def ticket(endpoint, now=None):
    """Says who we are to the maker of the browser (RFC 8292). Good for this maker only, for 12 hours."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    k, pub = site_key()
    u = urlsplit(endpoint)
    who = F.site_url("") if F.hosted() else ""
    part = lambda d: b64(json.dumps(d, separators=(",", ":")).encode())
    body = part({"typ": "JWT", "alg": "ES256"}) + "." + part({"aud": f"{u.scheme}://{u.netloc}", "exp": int(now or time.time()) + 43200, "sub": who.split("?")[0] if who.startswith("https://") else "https://giggy-terminal.vercel.app/"})
    r, s_ = decode_dss_signature(k.sign(body.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={body}.{b64(r.to_bytes(32, 'big') + s_.to_bytes(32, 'big'))}, k={pub}"


# ------------------------------------------------------------------ devices
def good_address(u):
    """Only the makers' own addresses: the server must never be sent anywhere else by what a browser claims."""
    try:
        x = urlsplit(str(u))
        h = (x.hostname or "").lower()
        return x.scheme == "https" and x.port in (None, 443) and not x.username and len(str(u)) < 1000 and (h in MAKERS or h.endswith(MAKER_ENDS))
    except ValueError:
        return False


def tag(endpoint):
    return hashlib.sha256(str(endpoint).encode()).hexdigest()[:24]


def _file(u=None):
    return (F.DATA / "users" / u if u else F.udir()) / "push.json"


def _read(f):
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return [x for x in d if isinstance(x, dict) and good_address(x.get("ep"))] if isinstance(d, list) else []
    except FileNotFoundError:
        return []
    except ValueError:
        return []


def devices():
    return _read(_file())


def _me():
    return F.uid() or "local"


def add(sub, name):
    ep = (sub or {}).get("endpoint") if isinstance(sub, dict) else None
    keys = sub.get("keys") if ep and isinstance(sub.get("keys"), dict) else {}
    try:
        p, a = un64(keys.get("p256dh", "")), un64(keys.get("auth", ""))
        assert good_address(ep) and len(p) == 65 and p[0] == 4 and len(a) == 16
        seal(b"x", p, a)                 # a point that is not on the curve is refused here, not when the first alert goes out
    except Exception:
        raise ValueError("This browser gave an answer we cannot use for alerts. Update it, or try another one.")
    k = tag(ep)
    with F.glock("push_owner"):
        own = F._gread("push_owner.json", {})
        was = own.get(k)
        if was and was != _me() and was != "local":
            f = _file(was)
            F.wjson(f, [x for x in _read(f) if x["id"] != k])
        own[k] = _me()
        F.wjson(F.DATA / "push_owner.json", own)
        L = [x for x in devices() if x["id"] != k]
        L.append({"id": k, "ep": ep, "p": keys["p256dh"], "a": keys["auth"], "name": " ".join(str(name or "").split())[:40] or "A device", "at": int(time.time())})
        for x in L[:-MOST]:
            own.pop(x["id"], None)
        F.wjson(F.DATA / "push_owner.json", own)
        F.wjson(_file(), L[-MOST:])
    return k


def drop(ids):
    """Forget devices of the person who is asking (or whose alert is being sent)."""
    ids = set(ids)
    with F.glock("push_owner"):
        own = F._gread("push_owner.json", {})
        for k in ids:
            if own.get(k) == _me():
                own.pop(k)
        F.wjson(F.DATA / "push_owner.json", own)
        F.wjson(_file(), [x for x in devices() if x["id"] not in ids])


def forget(u, keep=""):
    """A new password, signed out everywhere, or the account is gone: its devices get nothing any more, except the one with this id."""
    if not u:
        return
    with F.glock("push_owner"):
        own = F._gread("push_owner.json", {})
        F.wjson(F.DATA / "push_owner.json", {k: v for k, v in own.items() if v != u or k == keep})
        f = _file(u)
        if f.exists():
            F.wjson(f, [x for x in _read(f) if x["id"] == keep])


# ------------------------------------------------------------------ sending
def send(title, body, page="", mark="", timeout=8):
    """To every device of this person. Returns how many took it. A device that is gone (alerts turned off, browser removed) is forgotten."""
    L = devices()
    if not L:
        return 0
    note = json.dumps({"t": str(title)[:120], "b": str(body)[:900], "u": "/?q=" + requests.utils.quote(page) if page else "/", "g": str(mark)[:60]}, ensure_ascii=False).encode()
    if len(note) > 3500:
        note = json.dumps({"t": str(title)[:80], "b": str(body)[:300], "u": "/"}).encode()
    good, gone = 0, []
    for x in L:
        try:
            r = requests.post(x["ep"], data=seal(note, un64(x["p"]), un64(x["a"])), timeout=timeout, allow_redirects=False,
                              headers={"TTL": "14400", "Urgency": "high", "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "Authorization": ticket(x["ep"])})
            if r.status_code in (404, 410):
                gone.append(x["id"])
            elif r.status_code < 300:
                good += 1
            else:
                F.loop_log("push " + (urlsplit(x["ep"]).hostname or ""), RuntimeError(f"HTTP {r.status_code}"))
        except requests.RequestException as e:
            F.loop_log("push", RuntimeError(type(e).__name__))
    if gone:
        drop(gone)
    _count(good, len(L) - good - len(gone))
    return good


def _count(good, bad):
    """For the owner's page: how many alerts went out today and how many were not taken."""
    try:
        with F.glock("push_day"):
            d, day = F._gread("push_day.json", {}), time.strftime("%Y-%m-%d")
            if d.get("day") != day:
                d = {"day": day, "sent": 0, "failed": 0}
            d["sent"], d["failed"] = d["sent"] + good, d["failed"] + bad
            F.wjson(F.DATA / "push_day.json", d)
    except Exception as e:
        F.loop_log("push count", e)


def today():
    d = F._gread("push_day.json", {})
    return (d.get("sent", 0), d.get("failed", 0)) if d.get("day") == time.strftime("%Y-%m-%d") else (0, 0)


@F.fn("push", "Alerts on this phone or computer: turn them on or off", "ALRT", ticker=False, group="Portfolio", hidden=True)
def push(t="", a="", sub=None, name="", **kw):
    """Asked by the Alerts page only: ADD with what the browser gave, DEL with a device, TEST."""
    if F.hosted() and not F.uid():
        raise ValueError("Sign in first.")
    ar = str(a or "").split()
    what, said = (ar[0].upper() if ar else ""), ""
    if what == "ADD":
        add(sub, name)
    elif what == "DEL" and len(ar) > 1:
        drop([ar[1][:40]])
    elif what == "TEST":
        n = send("Research Terminal", "Alerts work on this device. A price you watch will show up like this.", "ALRT", "test")
        if not n:
            raise ValueError("The test did not get through. Turn alerts off and on again on this device.")
        said = f"Sent to {n} device{'s' if n != 1 else ''}."
    return {"title": "PUSH", "said": said, **state()}


def carry_over():
    """Once, after the update that brought this file: whoever has alerts already gets them through the ntfy app, and that stays so until they turn
    alerts on on a device or stop the app themselves. New people are only asked for the simple way."""
    done = F.DATA / "ntfy_moved"
    if not F.hosted() or done.exists():
        return
    with F.glock("ntfy_moved"):
        if done.exists():
            return
        ud, n = F.DATA / "users", 0
        for p in ud.iterdir() if ud.exists() else []:
            if (p / "ntfy_topic.txt").exists() and any((p / x).exists() and (p / x).stat().st_size > 4 for x in ("alerts.json", "filing_alerts.json", "digest.json")):
                (p / "ntfy_on").write_text("", encoding="utf-8")
                n += 1
        done.write_text(str(n), encoding="utf-8")


F.JOBS[:] = [j for j in F.JOBS if j[0] != "push start"] + [("push start", carry_over)]


def state():
    return {"key": site_key()[1], "devices": [{"id": x["id"], "name": x["name"], "at": x["at"]} for x in devices()]}
