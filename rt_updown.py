"""Up or down: before the market opens, pick whether SPY, QQQ and NVDA close higher or lower than the day before. On the site, or with buttons in Discord.

Everything is in data/updown.json: {"rounds": {day: {"p": {who: {ticker: "u" or "d"}}, "r": {ticker: [close before, close]}}}, "s": {who: {...}}, "show": {who: 1}}.
who is the member's id, or "x:" and the Discord id for somebody who pressed a button without having linked an account. Nobody's picks are shown to
others, only how many said up or down, and that only once enough people picked. A streak is shown to others only after its owner switched it on."""
import datetime as dt
import os
import re
import time

import rt_functions as F

FILE, LOCK = "updown.json", "updown"
NAMES = {"SPY": "S&P 500 fund", "QQQ": "Nasdaq 100 fund", "NVDA": "NVIDIA"}
TICK = list(NAMES)
ENOUGH = 5        # picks on one stock before the split is shown: with fewer it says who picked what, and it looks empty
KEEP = 12         # rounds that stay in the file
GIVE_UP = 6       # days after which a round without closing prices counts for nobody
OPEN = (9, 30)
F.SHARED_LOCKS.add(LOCK)
_TRY = {}


# ------------------------------------------------------------------ days and hours
def close_at(day):
    return (13, 0) if day.isoformat() in F.PAPER_EARLY else (16, 0)


def next_day(d, step=1):
    d += dt.timedelta(days=step)
    while not F._trading_day(d):
        d += dt.timedelta(days=step)
    return d


def round_now(now):
    """(day, open): the round to show. Before the bell it is today's, during the day today's but locked, from the close on the next trading day's."""
    d, hm = now.date(), (now.hour, now.minute)
    if F._trading_day(d):
        if hm < OPEN:
            return d, True
        if hm < close_at(d):
            return d, False
    return next_day(d), True


def is_open(day, now):
    return round_now(now) == (day, True)


def day_word(day, now):
    n = (day - now.date()).days
    return "today" if n == 0 else "tomorrow" if n == 1 else f"on {day:%A}"


# ------------------------------------------------------------------ the file
def read():
    d = F._gread(FILE, {})
    return {"rounds": d.get("rounds") or {}, "s": d.get("s") or {}, "show": d.get("show") or {}}


def save(d):
    for k in sorted(d["rounds"])[:-KEEP]:
        d["rounds"].pop(k)
    F.wjson(F.DATA / FILE, d)


def pick(who, day, t, side, now=None):
    """Save one pick. Returns everything this person picked for that day."""
    now = now or F.et_now()
    try:
        day = dt.date.fromisoformat(str(day))
    except ValueError:
        raise ValueError("That is not a day.") from None
    if t not in NAMES or side not in ("u", "d"):
        raise ValueError("Pick up or down for " + ", ".join(TICK) + ".")
    if not is_open(day, now):
        raise ValueError(f"Picks for {day:%A} are closed. They lock at 9:30 in the morning, New York time.")
    with F.glock(LOCK):
        d = read()
        mine = d["rounds"].setdefault(day.isoformat(), {}).setdefault("p", {}).setdefault(who, {})
        mine[t] = side
        save(d)
    return mine


def merge(did, uid_):
    """Somebody linked their Discord: what they picked there before now belongs to their account."""
    old = f"x:{did}"
    with F.glock(LOCK):
        d = read()
        hit = False
        for r in d["rounds"].values():
            p = r.get("p", {}).pop(old, None)
            if p:
                hit = True
                r["p"].setdefault(uid_, p)
        s = d["s"].pop(old, None)
        if s:
            hit = True
            m = d["s"].get(uid_)
            d["s"][uid_] = s if not m else {"st": max(s["st"], m["st"]), "best": max(s["best"], m["best"]), "n": s["n"] + m["n"], "ok": s["ok"] + m["ok"]}
        if hit:
            save(d)


def forget(u):
    dids = [k for k, v in F._dlinks().items() if v == u]
    with F.glock(LOCK):
        d = read()
        for who in [u] + [f"x:{x}" for x in dids]:
            d["s"].pop(who, None)
            d["show"].pop(who, None)
            for r in d["rounds"].values():
                r.get("p", {}).pop(who, None)
        save(d)


# ------------------------------------------------------------------ results
def score(s, picks, res):
    """The streak after one round. Right picks add up, one wrong pick starts it over. A close at exactly the same price counts for nobody."""
    s = dict(s or {"st": 0, "best": 0, "n": 0, "ok": 0})
    right = wrong = 0
    for t, side in picks.items():
        a, b = res.get(t) or (0, 0)
        if a == b:
            continue
        if (side == "u") == (b > a):
            right += 1
        else:
            wrong += 1
    if right or wrong:
        s["st"] = 0 if wrong else s["st"] + right
        s["best"] = max(s["best"], s["st"])
        s["n"], s["ok"] = s["n"] + right + wrong, s["ok"] + right
    return s


def two_closes(t, day):
    """[the close before, the close of that day], straight from the source: a kept copy could still hold a price from before the bell."""
    h = F.yft(t).history(period="1mo", interval="1d", auto_adjust=False)["Close"].dropna()
    L = [(i.date(), float(v)) for i, v in h.items()]
    i = next((k for k, x in enumerate(L) if x[0] == day), None)
    return [round(L[i - 1][1], 2), round(L[i][1], 2)] if i and L[i - 1][0] == next_day(day, -1) else None


def due(now, d):
    """Rounds that are over and not counted yet, oldest first, twenty minutes after the close."""
    out = []
    for k in sorted(d["rounds"]):
        day = dt.date.fromisoformat(k)
        h, m = close_at(day)
        if not d["rounds"][k].get("r") and now.replace(tzinfo=None) >= dt.datetime(day.year, day.month, day.day, h, m) + dt.timedelta(minutes=20):
            out.append(day)
    return out


def settle(now=None):
    now = now or F.et_now()
    for day in due(now, read()):
        k = day.isoformat()
        if time.time() - _TRY.get(k, 0) < 240 or F.yahoo_resting():
            return
        _TRY[k] = time.time()
        res = {}
        for t in TICK:
            try:
                res[t] = two_closes(t, day)
            except Exception as e:
                F._note_limit(e)
                F.loop_log(f"up or down {t}", e)
        if not all(res.get(t) for t in TICK):
            if (now.date() - day).days < GIVE_UP:
                return  # all of them or none, and in order: a streak must not depend on which price came first
            res = {t: [0, 0] for t in TICK}
        with F.glock(LOCK):
            d = read()
            r = d["rounds"].get(k)
            if not r or r.get("r"):
                continue
            r["r"] = res
            for who, p in r.get("p", {}).items():
                d["s"][who] = score(d["s"].get(who), p, res)
            save(d)


# ------------------------------------------------------------------ what a page or a message shows
def split(r, t):
    v = [p[t] for p in r.get("p", {}).values() if t in p]
    return len(v), round(100 * v.count("u") / len(v)) if len(v) >= ENOUGH else None


def result(r, t):
    a, b = (r.get("r") or {}).get(t) or (0, 0)
    return None if not a else {"chg": round((b / a - 1) * 100, 2), "side": "" if a == b else "u" if b > a else "d"}


def board(d, me=None, n=10):
    names, bn = {u: k for k, u in F.paper_names().items()}, F.banned()
    L = [{"name": names[u], "st": d["s"][u]["st"], "best": d["s"][u]["best"], "me": u == me} for u in d["show"] if u in names and u not in bn and d["s"].get(u, {}).get("st")]
    return sorted(L, key=lambda x: (-x["st"], -x["best"], x["name"].lower()))[:n]


def last_round(d, before):
    k = next((k for k in sorted(d["rounds"], reverse=True) if k < before), None)
    return k, d["rounds"].get(k) if k else None


def last_closes(day):
    """The price each pick is measured against, if it is known already."""
    try:
        c = F.closes(TICK, "5d")
        out = {}
        for t in TICK:
            s = c[t].dropna()
            if len(s) and s.index[-1].date() == next_day(day, -1):
                out[t] = round(float(s.iloc[-1]), 2)
        return out
    except Exception:
        return {}


def view(me, now=None):
    now, d = now or F.et_now(), read()
    day, open_ = round_now(now)
    r = d["rounds"].get(day.isoformat(), {})
    mine, px = r.get("p", {}).get(me, {}), last_closes(day) if open_ else {}
    rows = []
    for t in TICK:
        n, up = split(r, t)
        rows.append({"t": t, "name": NAMES[t], "my": mine.get(t, ""), "n": n, "up": up if (mine.get(t) or not open_) else None, "px": px.get(t)})
    k, lr = last_round(d, day.isoformat())
    last = None
    if lr:
        lm = lr.get("p", {}).get(me, {})
        last = {"day": F.day_text(k), "done": bool(lr.get("r")), "rows": [{"t": t, "my": lm.get(t, ""), **(result(lr, t) or {})} for t in TICK]}
    lock = dt.datetime(day.year, day.month, day.day, *OPEN, tzinfo=now.tzinfo)
    h, m = close_at(day)
    return {"type": "x", "x": "updown", "day": day.isoformat(), "word": day_word(day, now), "open": open_, "lock": int(lock.timestamp()), "ends": f"{(h - 1) % 12 + 1}:{m:02d}", "enough": ENOUGH,
            "rows": rows, "last": last, "me": d["s"].get(me) or {"st": 0, "best": 0, "n": 0, "ok": 0}, "show": me in d["show"], "name": F.my_name() or "", "board": board(d, me)}


@F.fn("updown", "Up or down: pick before the bell whether SPY, QQQ and NVDA close higher or lower, and keep a streak going", "UPDOWN", ticker=False, group="Community")
def updown(t="", a="", raw="", **kw):
    if F.hosted() and not F.uid():
        raise ValueError("Sign in first.")
    me, ar = F.uid() or "local", F.args(a)
    if ar[:1] == ["PICK"] and len(ar) == 4:
        pick(me, ar[1], ar[2], {"UP": "u", "DOWN": "d"}.get(ar[3]))
    elif ar[:1] == ["SHOW"]:
        F.no_banned()
        if len(ar) > 1:
            typed = str(raw or "").split()
            F.paper_set_name(ar[1], "NAME " + (typed[1] if len(typed) > 1 and typed[1].upper() == ar[1] else ar[1]))
        if not F.my_name():
            raise ValueError("Pick a public name first.")
        with F.glock(LOCK):
            d = read()
            d["show"][me] = 1
            save(d)
    elif ar[:1] == ["HIDE"]:
        with F.glock(LOCK):
            d = read()
            d["show"].pop(me, None)
            save(d)
    elif ar:
        raise ValueError("Type UPDOWN to open the page.")
    return {"title": "UPDOWN", "sub": "", "blocks": [view(me)], "source": "Closing prices from Yahoo, counted a little after the close. For fun, not advice."}


# ------------------------------------------------------------------ Discord: one message on a trading morning, with buttons
# DISCORD_UPDOWN_CHANNEL in settings.txt: the channel ID(s). Empty means nothing is ever posted. Buttons only work on messages of the bot, so there is no webhook for this.
ID = re.compile(r"ud:(\d{4}-\d\d-\d\d):([A-Z]{1,5}):([ud])")


def channels():
    if not os.environ.get("DISCORD_BOT_TOKEN", "").strip():
        return []
    return [c for c in re.split(r"[,\s]+", os.environ.get("DISCORD_UPDOWN_CHANNEL", "").strip()) if c.isdigit()]


def signed(v):
    return f"{v:+.2f}%"


def message(day, now=None):
    now, d = now or F.et_now(), read()
    text = ["Will they close higher or lower than the day before? Tap your picks before 9:30 am New York time. Only you see what you picked."]
    k, r = last_round(d, day.isoformat())
    if r and r.get("r") and any(result(r, t) for t in TICK):
        L = []
        for t in TICK:
            x = result(r, t)
            if not x:
                continue
            n, up = split(r, t)
            right = "" if up is None or not x["side"] else f", {up if x['side'] == 'u' else 100 - up}% of you had it right"
            L.append(f"**{t}** {signed(x['chg'])}{right}")
        text.append(f"**{F.day_text(k)}**\n" + "\n".join(L))
    top = board(d, n=3)
    if top:
        text.append("**Longest streaks**\n" + "\n".join(f"`{i + 1}.` {F._dc(x['name'])}, {x['st']} right in a row" for i, x in enumerate(top)))
    rows = [{"type": 1, "components": [{"type": 2, "style": st, "label": f"{t} {w}", "custom_id": f"ud:{day.isoformat()}:{t}:{s}"} for s, w, st in (("u", "up", 3), ("d", "down", 4))]} for t in TICK]
    rows.append({"type": 1, "components": [{"type": 2, "style": 5, "label": "Open on the site", "url": F.site_url("UPDOWN")}]})
    return {"embeds": [{"title": f"Up or down {day_word(day, now)}?", "color": 0xF5B544, "description": "\n\n".join(text), "footer": {"text": "For fun, no money involved. Not advice."}}],
            "components": rows, "allowed_mentions": {"parse": []}}


def press(custom_id, did):
    """Somebody pressed a button. The answer is only shown to them."""
    m = ID.fullmatch(str(custom_id or ""))
    if not m or not did:
        return F._dmsg("That button does not work any more.", ephemeral=True)
    linked = F.discord_linked_uid(did)
    who = linked or f"x:{did}"
    try:
        mine = pick(who, m[1], m[2], m[3])
    except ValueError as e:
        return F._dmsg(str(e), ephemeral=True)
    word = {"u": "up", "d": "down"}
    left = [t for t in TICK if t not in mine]
    s = read()["s"].get(who) or {}
    text = "Your picks: " + ", ".join(f"**{t} {word[mine[t]]}**" for t in TICK if t in mine) + ". " + (f"Still open: {' and '.join(left)}." if left else "All in. You can change them until 9:30 am New York time.")
    if s.get("st"):
        text += f"\nYou have {s['st']} right in a row."
    if not linked:
        text += "\nType /link once to keep one streak here and on the site."
    return F._dmsg(text, ephemeral=True)


def post_morning(now=None):
    now, ch = now or F.et_now(), channels()
    if not ch or not F._trading_day(now.date()) or not (8, 30) <= (now.hour, now.minute) < (9, 20):
        return
    day = now.date().isoformat()
    with F.glock("updown_post"):
        st = F._gread("updown_post.json", {})
        sent = st.get("sent", []) if st.get("day") == day else []
        todo = [c for c in ch if c not in sent]
        if not todo:
            return
        pl = message(now.date(), now)
        for c in todo:
            try:
                F._discord_post("bot", c, pl)
                sent.append(c)
                F.wjson(F.DATA / "updown_post.json", {"day": day, "sent": sent})
            except Exception as e:
                F.loop_log("up or down post", e)


def post_test():
    """The owner asked for the message now, in the channels it will go to."""
    ch = channels()
    if not ch:
        raise ValueError("Add DISCORD_BOT_TOKEN and DISCORD_UPDOWN_CHANNEL (the channel ID) to settings.txt first, then restart.")
    now = F.et_now()
    pl = message(round_now(now)[0], now)
    for c in ch:
        F._discord_post("bot", c, pl)
    return len(ch)


def job():
    settle()
    post_morning()


F.JOBS[:] = [j for j in F.JOBS if j[0] != "updown"] + [("updown", job)]
