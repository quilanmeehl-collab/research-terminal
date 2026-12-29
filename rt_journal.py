"""Trade journal: bring in trades, see what works.

One page function answers every view and command (shapes in the journal API notes). Everything is this person's own file,
found through F.udir() only: nothing in a request can point at somebody else. Nothing from a journal is logged or sent on."""
import base64, collections, contextlib, csv, datetime as dt, io, json, math, re, secrets, threading, time, zlib
from zoneinfo import ZoneInfo
import rt_functions as F
import rt_journal_read as R
import rt_journal_core as C
import rt_journal_bars as B

SOURCE = "Your own trade files and what you add. News days: federalreserve.gov and bls.gov release calendars."
TIMEZONES = ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "UTC", "Europe/London", "Europe/Berlin", "Europe/Athens",
             "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney"]
VIEWS = {"home", "days", "day", "trades", "trade", "stats", "rules", "accounts", "settings", "export", "bars", "new"}
# the words the page is opened with
PAGES = {"review": ("trades", {"setup": "", "status": "closed", "fold": True}), "import": ("accounts", {}), "overview": ("home", {})}
SIDES = {1: "buy", -1: "sell", 0: "expired or assigned"}
HOW = ("Where the file comes from. Tradovate: Accounts, the gear by the account, Orders tab, pick dates, Go, Download CSV. "
       "TopstepX and other ProjectX firms: Trades tab at the bottom, Export. NinjaTrader 8: New, Trade Performance, Generate, right click the Executions or Trades tab, Export. "
       "TradingView: trading panel, your broker's name, Export data, Order history. Webull: order history, the download icon. thinkorswim: Monitor, Account Statement, Export to file.")


def bad(msg):
    raise ValueError(msg)


def text_(v, n):
    return " ".join(str(v if v is not None else "").split())[:n]


def number(v, what, low=None):
    x = F.num(str(v).replace(",", "").replace("$", "") if isinstance(v, str) else v)
    if x is None or abs(x) > 1e9 or (low is not None and x <= low):
        bad(f"{what} needs to be a number" + (f" above {low:g}." if low is not None else "."))
    return x


def ident(v, what="trade"):
    try:
        i = int(v)
    except (TypeError, ValueError, OverflowError):
        i = None
    if i is None or not 0 <= i < 2 ** 62:
        bad(f"Which {what}? Nothing was picked.")
    return i


def day_(v):
    try:
        return dt.date.fromisoformat(str(v)).isoformat()
    except ValueError:
        bad("A date looks like 2027-03-04.")


def zone_(v):
    v = str(v or "")
    try:
        if not re.fullmatch(r"[A-Za-z_]+(/[A-Za-z_]+){0,2}", v):
            raise KeyError(v)
        ZoneInfo(v)
    except Exception:
        bad("That time zone is not known.")
    return v


def account_(con, v):
    a = con.execute("SELECT * FROM accounts WHERE id=?", (ident(v, "account"),)).fetchone()
    return a if a is not None else bad("That account does not exist.")


def new_account(con, name, tz=None, fees=None, paper=0):
    if con.execute("SELECT COUNT(*) n FROM accounts").fetchone()["n"] >= C.MAX_ACCOUNTS:
        bad(f"You can have up to {C.MAX_ACCOUNTS} accounts.")
    return con.execute("INSERT INTO accounts(name,tz,fees,paper) VALUES(?,?,?,?)", (name, tz, json.dumps(fees or {}), paper)).lastrowid


def lists(con):
    return {"setups": C.kv(con, "setups", C.SETUPS), "mistakes": C.kv(con, "mistakes", C.MISTAKES), "feelings": C.kv(con, "feelings", C.FEELINGS), "grades": C.GRADES}


# ------------------------------------------------------------------ import
def file_text(a):
    big = "That file is over 3 MB. Export a shorter date range and bring it in piece by piece."
    if a.get("gz"):
        try:
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = d.decompress(base64.b64decode(a["gz"]), R.MAX_TEXT + 1)
            if len(data) <= R.MAX_TEXT and not d.eof:
                raise ValueError("cut short")
        except Exception:
            bad("That file did not arrive whole. Try again.")
        if len(data) > R.MAX_TEXT:
            bad(big)
        out = R.decode(data)
    else:
        out = str(a.get("text") or "").lstrip("\ufeff")
        if len(out) > R.MAX_TEXT:
            bad(big)
    if not out.strip():
        bad("That file is empty.")
    if out.startswith(("PK\x03\x04", "%PDF")):
        bad("That is a spreadsheet or PDF file. Export as CSV (plain text) instead.")
    return out


def dedupe(con, account, fills, fmt):
    """Which fills are not in this account yet. Counted by quantity, so the same file twice, two files that overlap,
    and a fill shown as one line in one file and as two in another all come out once.
    Returns (new fills, repeats, fills that may be the same trade told by another kind of export)."""
    by_bid, by_key, loose, other = {}, {}, {}, {}
    for r in con.execute("SELECT bid,wall,sym,side,price,qty,fmt FROM fills WHERE account=?", (account,)):
        k = (r["wall"][:19], r["sym"], r["side"], round(r["price"], 6))
        by_key[k] = by_key.get(k, 0) + r["qty"]
        if r["bid"]:
            b = (r["bid"], r["sym"], r["side"], round(r["price"], 6))
            by_bid[b] = by_bid.get(b, 0) + r["qty"]
        if not r["bid"] or r["fmt"] == "manual":  # a trade typed by hand has no broker id either
            loose[k] = loose.get(k, 0) + r["qty"]
        if r["fmt"] != fmt:
            other.setdefault((r["sym"], r["wall"][:10]), {})[k] = r["side"]
    new, repeats, used = [], 0, {}
    for f in fills:
        k = (f["wall"][:19], f["sym"], f["side"], round(f["price"], 6))
        need = f["qty"]
        pools = [(by_bid, (f["bid"], f["sym"], f["side"], round(f["price"], 6))), (loose, k)] if f["bid"] else [(by_key, k)]
        for pool, key in pools:
            take = min(need, pool.get(key, 0))
            if take > C.EPS:
                pool[key] -= take
                need -= take
                used[k] = used.get(k, 0) + take
        if need <= C.EPS:
            repeats += 1
            continue
        if f["fee"] is not None and need < f["qty"]:
            f = dict(f, fee=f["fee"] * need / f["qty"])
        new.append(dict(f, qty=round(need, 8)))
    maybe = []
    for f in new:
        near = other.get((f["sym"], f["wall"][:10]), {})
        if any(side == f["side"] and by_key.get(k, 0) - used.get(k, 0) > C.EPS for k, side in near.items()):
            maybe.append(f)
    return new, repeats, maybe


def stamp(f, zone, tz):
    return C.stamp(f["wall"], zone, tz, f["date_only"]) + (4 * 3600 if f["date_only"] and not f["side"] else 0)


def would_be(con, account, new, fmt, tz):
    """The account's fills as they would be after this import: (closing rows with nothing to close, same-day round trips seen)."""
    rows = [dict(r) for r in con.execute("SELECT * FROM fills WHERE account=?", (account,))]
    top = max((r["id"] for r in rows), default=0)
    for i, f in enumerate(new, 1):
        zone = None if f["zone"] is None else str(f["zone"])
        rows.append(dict(f, id=top + i, account=account, ts=stamp(f, zone, tz), grp=f.get("grp", ""), fmt=fmt, added=0, expiry=f.get("expiry")))
    unmatched, same_day = [], False
    for g in C.grouped(rows):
        C.build(g, {}, {}, (), unmatched)
        days = {}
        for f in g:
            if f["date_only"]:
                days.setdefault(f["wall"][:10], []).append(C._closing(f))
        same_day |= any(len(v) > 2 and True in v and False in v for v in days.values())
    return unmatched, same_day


def unmatched_text(unmatched):
    n = len(unmatched)
    if not n:
        return None
    tail = " in this file. Export a longer period to include " + ("it." if n == 1 else "them.")
    if all(f["side"] <= 0 for f in unmatched):
        return (f"{n} sale has no purchase" if n == 1 else f"{n} sales have no purchase") + tail
    return (f"{n} closing row has no opening trade" if n == 1 else f"{n} closing rows have no opening trade") + tail


def match_account(name, known, accounts):
    """The journal account a name in a file belongs to: what was matched before (even if renamed since), else the same name."""
    i = known.get(name.lower())
    if i in accounts:
        return i
    return next((i for i, a in accounts.items() if a["name"].lower() == name.lower() and not a["paper"]), None)


def free_name(name, taken):
    """The name, with a number behind it when an account is already called that."""
    taken = {x.lower() for x in taken}
    out, n = name, 1
    while out.lower() in taken:
        n += 1
        out = f"{name[:36]} {n}"
    return out


def targets(a, answers, names, label, known, accounts):
    """Where the fills of each file account go: {name in file (or None for all): (account id or None, name for a new one)}."""
    chosen, wanted = None, None
    if a.get("account") == "new":
        only = names[0] if len(names) == 1 else None
        wanted = free_name(text_(a.get("new_name"), 40) or only or label, [x["name"] for x in accounts.values()])
    elif a.get("account") not in (None, ""):
        chosen = ident(a["account"], "account")
        if chosen not in accounts:
            bad("That account does not exist.")
        if accounts[chosen]["paper"]:
            bad("The paper account fills itself. Pick another account for a file.")
    if len(names) > 1 and answers.get("accounts") != "one":
        out = {n: (match_account(n, known, accounts), n) for n in names}
        out[""] = (chosen, wanted or label)  # rows with no account written on them
        return out
    if wanted:
        return {None: (None, wanted)}
    name = names[0] if len(names) == 1 else None
    if chosen is None:
        chosen = match_account(name, known, accounts) if name else None
        if chosen is None and any(not x["paper"] for x in accounts.values()):
            bad("Pick the account this file belongs to.")
    return {None: (chosen, name or label)}


_BIG = threading.BoundedSemaphore(1)


@contextlib.contextmanager
def big_file(text):
    """Reading a long file takes seconds and a lot of memory, so each worker reads one at a time. Short ones do not wait."""
    if len(text) < 150_000:
        yield
        return
    if not _BIG.acquire(timeout=25):
        bad("Several long files are being read right now. Try again in a minute.")
    try:
        yield
    finally:
        _BIG.release()


def check(a):
    """Read a file and say what would happen. Saves nothing. Returns (preview, plan for the import)."""
    text = file_text(a)
    with big_file(text):
        return _check(a, text)


def _check(a, text):
    answers = a.get("answers") if isinstance(a.get("answers"), dict) else {}
    with C.reading() as con:
        accounts = {r["id"]: dict(r) for r in con.execute("SELECT * FROM accounts")}
        remembered, points, known = C.kv(con, "mappings", {}), C.kv(con, "point_values", {}), C.kv(con, "file_accounts", {})
    res = R.read(text, answers, remembered)
    fmt, out = res["format"], res["out"]
    base = {"view": "import_check", "format": fmt, "label": R.LABEL.get(fmt), "account": None, "ready": False, "fills": 0, "new": 0, "repeats": 0,
            "skipped": out.skipped, "first": None, "last": None, "sample": [], "problems": out.problems, "questions": [], "columns": res["columns"],
            "notes": [], "unmatched": 0, "file_accounts": [],
            "sure": next((x[5] for x in R.FORMATS if x[0] == fmt), "You named the columns, so check the sample rows." if fmt in ("mapped", "mapped_trades") else ""), "mapping": res["mapping"], "guess": None}
    if fmt in ("mapped", "mapped_trades"):
        base["guess"] = {"fields": R.MAP_FIELDS, "columns": res["columns"]}
    if fmt == "robinhood":
        base["notes"].append("Futures and crypto are not in Robinhood's report.")
    if not fmt:
        if not res["columns"]:
            base["problems"] = ["This does not look like a table of trades. Export as CSV from your broker. " + HOW]
        else:
            base["notes"].append(HOW)
            base["questions"] = [{"id": "mapping", "text": "Which column is which? You say it once, then it is remembered.",
                                  "fields": R.MAP_FIELDS, "columns": res["columns"], "default": res["guess"]}]
        return base, None
    given = dict(answers.get("mult") or {}) if isinstance(answers.get("mult"), dict) else {}
    fills, extra = R.finish(res, dict(answers, mult={**points, **given}))
    for sym in sorted(out.warned)[:8]:
        out.problems.append(f"{sym} had a split or received shares in this file. Those rows are not counted. Check its trades.")
    ask = []
    if extra["dates_ambiguous"] and answers.get("dates") not in ("mdy", "dmy"):
        ask.append({"id": "dates", "text": "Are the dates month first (3/4 is March 4) or day first (3/4 is April 3)?", "options": ["mdy", "dmy"], "default": "mdy"})
    for root in sorted({f["root"] for f in fills if not f["mult"] or f["mult"] <= 0}):
        ask.append({"id": "mult", "root": root, "text": f"How many dollars is a 1 point move in one {root} contract worth?"})
    for f in fills:
        f["wall"] = f.pop("naive").isoformat()
        f["acct"] = text_(f.get("acct"), 40)
    if fills and fmt != "robinhood" and all(f["fee"] is None for f in fills):
        base["notes"].append("This file has no charges. Set a fee per contract on the account to see results after costs.")
    names = sorted({f["acct"] for f in fills if f["acct"]})
    where = targets(a, answers, names, R.LABEL[fmt] if fmt not in ("mapped", "mapped_trades") else "My account", known, accounts)
    split = None not in where
    parts = {}
    for f in fills:
        parts.setdefault(f["acct"] if split else None, []).append(f)
    choice = answers.get("overlap")
    tz_of, plan, repeats, maybe_n, unmatched, same_day = {}, [], 0, 0, [], False
    with C.reading() as con:
        for key, mine in parts.items():
            aid, name = where[key]
            new, rep, maybe = dedupe(con, aid if aid is not None else -1, mine, fmt)
            maybe_n += len(maybe)
            if maybe and choice == "skip":
                drop = {id(f) for f in maybe}
                new, rep = [f for f in new if id(f) not in drop], rep + len(maybe)
            repeats += rep
            saved = accounts[aid]["tz"] if aid is not None else None
            tz_of[key] = zone_(answers["tz"]) if answers.get("tz") and not saved else saved or C.NY.key
            u, s = would_be(con, aid if aid is not None else -1, new, fmt, tz_of[key])
            unmatched += u
            same_day |= s
            plan.append({"account": aid, "name": name, "key": key, "new": new, "tz": tz_of[key]})
    if maybe_n and choice not in ("skip", "add"):
        ask.append({"id": "overlap", "options": ["skip", "add"], "text": f"{maybe_n} fills may already be here from a different kind of export "
                    "for the same days. Skip them, or add them as separate trades?"})
    blocking = bool(ask)
    if len(names) > 1:
        base["file_accounts"] = [{"name": n, "fills": sum(f["acct"] == n for f in fills), "account": match_account(n, known, accounts)} for n in names]
        ask.append({"id": "accounts", "text": f"This file holds {len(names)} accounts. Keep them apart?", "options": ["split", "one"], "default": "split"})
        if split:
            missing = sum(p["account"] is None for p in plan if p["new"])
            if len(accounts) + missing > C.MAX_ACCOUNTS:
                out.problems.append(f"This file would take you over {C.MAX_ACCOUNTS} accounts, the most a journal holds. Remove an account, or keep them as one.")
                blocking = True
    naive = any(f["zone"] is None and not f["date_only"] for f in fills)
    if naive and any(p["account"] is None or not accounts[p["account"]]["tz"] for p in plan):
        ask.append({"id": "tz", "text": "This file does not say which time zone its times are in. Which is it? Asked once for this account.",
                    "options": TIMEZONES, "default": C.NY.key})
    if unmatched_text(unmatched):
        out.problems.append(unmatched_text(unmatched))
    if same_day:
        base["notes"].append("Same-day round trips are shown as one trade because the file has no times.")
    asked_new = a.get("account") == "new"
    if asked_new and None in where:
        base["new_name"] = where[None][1]
        if len(accounts) >= C.MAX_ACCOUNTS:
            out.problems.append(f"A journal holds {C.MAX_ACCOUNTS} accounts. Remove one, or put this file into one you have.")
            blocking = True
    walls = sorted(f["wall"] for f in fills)
    base.update(ready=bool(fills) and not blocking, account=None if split else where[None][0], fills=len(fills), new=sum(len(p["new"]) for p in plan),
                repeats=repeats, questions=ask, unmatched=len(unmatched), first=walls[0][:10] if walls else None, last=walls[-1][:10] if walls else None,
                sample=[{"time": f["wall"][:10] if f["date_only"] else f["wall"][:19].replace("T", " "), "symbol": f["symbol"],
                         "side": SIDES[f["side"]], "qty": f["qty"], "price": f["price"], "fee": f["fee"]} for f in fills[:5]])
    if not fills and not out.problems:
        base["problems"] = ["No filled trades were found in this file."]
    return base, {"parts": plan, "fresh": asked_new, "naive": naive, "mult": given, "mapping": res["mapping"], "signature": res["signature"],
                  "names": {p["key"]: p["name"] for p in plan if p["key"]} if split else {names[0]: names[0]} if len(names) == 1 else {}}


def add_fills(con, account, import_id, fills, fmt, tz):
    have = {}
    for r in con.execute("SELECT fp FROM fills WHERE account=?", (account,)):
        key, _, n = r["fp"].rpartition("|#")
        have[key] = max(have.get(key, 0), int(n))
    now = time.time()
    for f in fills:
        # an id from the broker names the fill whatever time zone the file was written in
        key = (f"b|{f['bid']}" if f["bid"] else f"t|{f['wall'][:19]}") + f"|{f['sym']}|{f['side']}|{f['price']:g}"
        have[key] = have.get(key, 0) + 1
        zone = None if f["zone"] is None else str(f["zone"])
        if f.get("say"):  # what another journal or spreadsheet already had to say about this trade
            con.execute("INSERT OR IGNORE INTO tags VALUES(?,?,?)", (f"{account}:{key}|#{have[key]}", account, json.dumps(f["say"])))
        con.execute("INSERT INTO fills(account,import,fp,bid,ts,wall,zone,date_only,sym,root,kind,label,expiry,mult,side,qty,price,fee,oc,grp,fmt,added,how) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (account, import_id, f"{key}|#{have[key]}", f["bid"], stamp(f, zone, tz), f["wall"], zone, int(f["date_only"]), f["sym"], f["root"], f["kind"],
                     f["label"], f.get("expiry"), f["mult"], f["side"], f["qty"], f["price"], f["fee"], f["oc"], f.get("grp", ""), fmt, now, f.get("how")))


def room(con, more):
    if con.execute("SELECT COUNT(*) n FROM fills").fetchone()["n"] + more > C.MAX_FILLS:
        bad(f"A journal holds up to {C.MAX_FILLS:,} fills. Undo an old import or delete an account to make room.")


def no_news(day):
    return {"known": False, "events": []}


def import_confirm(a):
    preview, plan = check(a)
    if not preview["ready"]:
        bad(preview["problems"][-1] if preview["problems"] and not [q for q in preview["questions"] if q["id"] not in ("tz", "accounts")]
            else "Answer the questions about this file first.")
    fmt = preview["format"]
    with C.writing() as con:
        total, repeats = 0, preview["repeats"]
        for p in plan["parts"]:
            if p["account"] is not None:
                account_(con, p["account"])
                p["new"], rep, _ = dedupe(con, p["account"], p["new"], fmt)  # again under the lock: two taps must not add twice
                repeats += rep
            total += len(p["new"])
        if plan["mapping"]:
            m = C.kv(con, "mappings", {})
            m[plan["signature"]] = plan["mapping"]
            C.kv_set(con, "mappings", dict(list(m.items())[-30:]))
        if plan["mult"]:
            pv = C.kv(con, "point_values", {})
            pv.update({text_(k, 12).upper(): number(v, "Point value", 0) for k, v in plan["mult"].items()})
            C.kv_set(con, "point_values", dict(list(pv.items())[-200:]))
        if total:
            room(con, total)
        made = []
        for p in plan["parts"]:
            if p["account"] is None and p["new"]:
                twin = con.execute("SELECT id FROM accounts WHERE paper=0 AND lower(name)=lower(?)", (p["name"],)).fetchone()
                if plan["fresh"] and (p["key"] is None or p["key"] == ""):  # asked for a new one: never an old one with that name
                    p["name"] = free_name(p["name"], [r["name"] for r in con.execute("SELECT name FROM accounts")])
                    twin = None
                if twin:  # a second tap made it a moment ago
                    p["account"] = twin["id"]
                    p["new"], rep, _ = dedupe(con, twin["id"], p["new"], fmt)
                    repeats += rep
                else:
                    p["account"] = new_account(con, p["name"], p["tz"] if plan["naive"] else None)
                    made.append(p["name"])
            elif p["account"] is not None and plan["naive"]:
                con.execute("UPDATE accounts SET tz=? WHERE id=? AND tz IS NULL", (p["tz"], p["account"]))
        known = C.kv(con, "file_accounts", {})
        for p in plan["parts"]:
            name = plan["names"].get(p["key"] if p["key"] is not None else next(iter(plan["names"]), None))
            if name and p["account"] is not None:
                known[name.lower()] = p["account"]
        C.kv_set(con, "file_accounts", dict(list(known.items())[-200:]))
        total = sum(len(p["new"]) for p in plan["parts"])
        if not total:
            return {"msg": "Nothing new: every fill in this file is already in the journal.", "import_id": None, "added": 0, "repeats": repeats, "trades": 0}
        if con.execute("SELECT COUNT(*) n FROM imports").fetchone()["n"] >= 2000:
            con.execute("DELETE FROM imports WHERE id=(SELECT MIN(id) FROM imports)")
        busy = [p for p in plan["parts"] if p["new"]]
        iid = con.execute("INSERT INTO imports(account,ts,format,name,added,repeats,skipped) VALUES(?,?,?,?,?,?,?)",
                          (busy[0]["account"], time.time(), fmt, text_(a.get("name"), 100), total, repeats, sum(preview["skipped"].values()))).lastrowid
        for p in busy:
            add_fills(con, p["account"], iid, p["new"], fmt, p["tz"])
            C.rebuild(con, p["account"])
        ids = {p["account"] for p in busy}
        C.kv_set(con, "import_accounts", dict(list({**C.kv(con, "import_accounts", {}), str(iid): [p["account"] for p in busy]}.items())[-2000:]))
        n = sum(t["account_id"] in ids for t in C.load(con, no_news))
    where = f"These {len(ids)} accounts now have" if len(ids) > 1 else "This account now has"
    msg = f"Added {total} fills" + (f", {repeats} were already there" if repeats else "") + f". {where} {n} trades."
    if made:
        msg += " New: " + ", ".join(made) + "."
    more = [p for p in preview["problems"] if "no purchase" in p or "no opening" in p or "split or received" in p] + preview["notes"]
    return {"msg": " ".join([msg] + more), "import_id": iid, "added": total, "repeats": repeats, "trades": n}


def import_undo(a):
    with C.writing() as con:
        imp = con.execute("SELECT * FROM imports WHERE id=? AND undone=0", (ident(a.get("id"), "import"),)).fetchone()
        if imp is None:
            bad("That import is not there, or was already undone.")
        touched = [r["account"] for r in con.execute("SELECT DISTINCT account FROM fills WHERE import=?", (imp["id"],))]
        n = con.execute("DELETE FROM fills WHERE import=?", (imp["id"],)).rowcount
        con.execute("UPDATE imports SET undone=1 WHERE id=?", (imp["id"],))
        for account in touched:
            C.rebuild(con, account)
    return {"msg": f"Removed {n} fills. If a later file also held some of them, bring that file in again."}


# ------------------------------------------------------------------ accounts, trades by hand, paper
def account_save(a):
    name = text_(a.get("name"), 40)
    fees = a.get("fees")
    if fees is not None:
        if not isinstance(fees, dict) or len(fees) > 60:
            bad("Fees are a short list of symbol and dollars per contract.")
        fees = {("*" if k == "*" else text_(k, 12).upper()): number(v, "A fee") for k, v in fees.items() if str(v).strip() != ""}
        if any(v < 0 or v > 1000 for v in fees.values()):
            bad("A fee per contract is between 0 and 1,000 dollars.")
    tz = zone_(a["tz"]) if a.get("tz") else None
    with C.writing() as con:
        if a.get("id") is None:
            if not name:
                bad("Give the account a name.")
            return {"msg": "Account added.", "id": new_account(con, name, tz, fees)}
        acc = account_(con, a["id"])
        con.execute("UPDATE accounts SET name=?, tz=?, fees=? WHERE id=?",
                    (name or acc["name"], tz or acc["tz"], acc["fees"] if fees is None else json.dumps(fees), acc["id"]))
        if tz and tz != acc["tz"]:  # times that came without a zone move with it
            for r in con.execute("SELECT id,wall FROM fills WHERE account=? AND zone IS NULL AND date_only=0", (acc["id"],)).fetchall():
                con.execute("UPDATE fills SET ts=? WHERE id=?", (C.stamp(r["wall"], None, tz, 0), r["id"]))
        C.rebuild(con, acc["id"])
    return {"msg": "Account saved.", "id": acc["id"]}


def account_delete(a):
    if a.get("confirm") != "DELETE":
        bad("Type DELETE to remove the account and its trades.")
    with C.writing() as con:
        acc = account_(con, a.get("id"))
        for t in ("fills", "trades", "tags"):
            con.execute(f"DELETE FROM {t} WHERE account=?", (acc["id"],))
        con.execute("DELETE FROM imports WHERE account=? AND id NOT IN (SELECT import FROM fills WHERE import IS NOT NULL)", (acc["id"],))
        con.execute("DELETE FROM accounts WHERE id=?", (acc["id"],))
    return {"msg": "Account and its trades removed."}


def when_(v, default):
    """A New York time typed by hand: (wall text, date only)."""
    if not v:
        return default, 0
    t = R.parse_time(str(v))
    if not t:
        bad("A time looks like 2027-03-04 09:41.")
    return t[0].isoformat(), int(t[2])


def hand_fill(sym, side, qty, price, wall, date_only, fee, oc, grp):
    return dict(sym, symbol=sym["label"], wall=wall, zone=C.NY.key, date_only=date_only, side=side, qty=qty, price=price, fee=fee,
                bid=f"hand-{secrets.token_hex(8)}", oc=oc, grp=grp)


def now_ny():
    return C.ny(time.time()).replace(tzinfo=None, microsecond=0).isoformat()


KINDS = {"stk", "opt", "fut", "coin"}


def typed_parts(a, day):
    """What was traded: [[contract, side or None]]. One line of text, or the boxes of the form: kind, and for an option its legs. More than one
    leg is a spread. day: the day it was opened, for dates without a year."""
    raw, kind = text_(a.get("symbol"), 40).upper().lstrip("$"), str(a.get("kind") or "")
    if kind and kind not in KINDS:
        bad("A trade is a stock, an option, a future or a coin.")
    if a.get("legs") is not None:
        return typed_legs(raw, a["legs"], day)
    if kind == "coin":
        coin = re.sub(r"[-/ ]?USD[TC]?$", "", raw) or raw
        if not re.fullmatch(r"[A-Z0-9]{2,10}", coin):
            bad("Which coin was it? For example BTC or SOL.")
        return [[{"sym": coin + "-USD", "root": coin + "-USD", "kind": "stk", "label": coin + "-USD", "mult": 1}, None]]
    on = dt.date.fromisoformat(day)
    if kind != "fut":
        o = R.read_option(raw, on)
        if o and None in o.values():
            bad(f"That is an option. Add {R.option_gap(o)}, for example SPY 600c 1/15.")
        if o:
            return [[option_(o["under"], o["cp"], o["strike"], o["expiry"], day), None]]
    if kind == "stk":
        ok = re.fullmatch(r"[A-Z0-9]{1,6}(?:[.\- ][A-Z]{1,4})?", raw) and re.search("[A-Z]", raw)
        return [[{"sym": raw, "root": raw, "kind": "stk", "label": raw, "mult": 1}, None]] if ok else bad("Type the ticker of the stock, for example AAPL.")
    raw = raw.removesuffix("=F")
    sym = R.parse_symbol(raw, "fut" if kind == "fut" or raw in R.POINT else None, on.year)
    if not sym:
        bad("Which future was it? For example MNQ or ESH7." if kind == "fut" else "Type a symbol, for example MNQ, ESH7, AAPL or SPY 600c 1/15.")
    return [[sym, None]]


def option_(under, cp, strike, expiry, day):
    sym = R.option(under, cp, strike, expiry) or bad(f"{under[:8]} is not a future with options this journal knows.")
    if expiry < day:
        bad("That option had already expired on the day you got in. Check the expiration date and the day.")
    return sym


def typed_legs(under, rows, day):
    """An option from its boxes. A spread is up to four legs on the same stock, index or future."""
    under = re.sub(r"(?<=[A-Z])[-/ ](?=[A-Z]$)", ".", under)
    if not re.fullmatch(r"/[A-Z0-9]{1,4}|[A-Z0-9]{1,6}(?:\.[A-Z])?", under) or not re.search("[A-Z]", under):
        bad("Which stock or index is the option on? Type its ticker, for example SPY.")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4 or not all(isinstance(r, dict) for r in rows):
        bad("An option trade has one to four legs.")
    out = []
    for r in rows:
        cp = {"c": "C", "call": "C", "p": "P", "put": "P"}.get(str(r.get("cp") or "").lower()) or bad("Was it a call or a put?")
        side = {"long": 1, "short": -1}.get(str(r.get("side") or "").lower())
        if not side and len(rows) > 1:
            bad("Say for every leg if you bought or sold it.")
        out.append([option_(under, cp, number(r.get("strike"), "The strike", 0), day_(r.get("expiry")), day), side])
    if len(out) > 1:
        names = {(s["sym"], side) for s, side in out}
        if len(names) < 2 or any((s["sym"], -side) in names for s, side in out):
            bad("Two of those legs are the same contract. Check the strikes and dates.")
    return out


def typed_trade(a, was=None):
    """What was typed in for one trade, checked: contract, side, size, prices, times and charges. was: what it was before, when one is changed."""
    now = now_ny()
    given = a.get("time") or a.get("date")
    w1, d1 = when_(given, now)
    parts = was if was and not text_(a.get("symbol"), 40) else typed_parts(a, w1[:10])
    side = {"long": 1, "short": -1}.get(str(a.get("side", "")).lower())
    if len(parts) > 1:  # one price for the whole spread. It stands on the first leg, the others carry none
        if not side:
            bad("Did you pay for the spread, or did you get paid?")
        lead = next((i for i, x in enumerate(parts) if x[1] == side), None)
        if lead is None:
            bad("You paid for it, so at least one leg has to be one you bought." if side > 0 else "You got paid for it, so at least one leg has to be one you sold.")
        parts = [parts[lead]] + parts[:lead] + parts[lead + 1:]
    else:
        side = side or parts[0][1]
        if not side:
            bad("Was it long (bought first) or short (sold first)?")
        parts = [[parts[0][0], side]]
    qty = number(a.get("qty"), "Size", 0)
    fut = parts[0][0]["kind"] == "fut"
    entry = number(a.get("entry"), "Entry price", None if fut or len(parts) > 1 else 0)
    if entry < 0 and not fut:
        bad("The price in cannot be below zero.")
    exit_ = None if a.get("exit") in (None, "") else number(a.get("exit"), "Exit price", None if fut else -1)
    if exit_ is not None and exit_ < 0 and not fut:
        bad("The price out cannot be below zero.")
    fee = None if a.get("fee") in (None, "") else number(a.get("fee"), "Fee")
    w2, d2 = when_(a.get("exit_time"), w1 if given else now)
    d2 = d2 if a.get("exit_time") else d1
    if exit_ is not None and d1 != d2:  # a time for one half only
        if d2 and w2[:10] == w1[:10]:
            w2, d2 = w1, d1  # in at 9:41, out some time that day: the way in keeps its time, how long it lasted stays unknown
        else:
            d1 = d2 = 1
    if exit_ is not None and w2 < w1:
        bad("The exit is before the entry.")
    return {"parts": parts, "side": side, "qty": qty, "entry": entry, "exit": exit_, "fee": fee, "in": (w1, d1), "out": (w2, d2), "given": given}


def point_value(con, sym, given=None):
    """What one point of a future is worth. given: typed in with the trade, for one this site does not know. It is kept for the next time."""
    if sym["kind"] != "fut":
        return
    own = C.kv(con, "point_values", {})
    if not sym["mult"] and not own.get(sym["root"]) and given not in (None, ""):
        own[sym["root"]] = number(given, "What one point is worth", 0)
        C.kv_set(con, "point_values", dict(list(own.items())[-200:]))
    sym["mult"] = own.get(sym["root"]) or sym["mult"] or bad(f"How many dollars is one point of {sym['root']} worth? Add that too.")


def trade_add(a):
    x, new = typed_trade(a), written(a)
    with C.writing() as con:
        for sym, _ in x["parts"]:
            point_value(con, sym, a.get("mult"))
        if a.get("account") is None:
            r = con.execute("SELECT * FROM accounts WHERE paper=0 ORDER BY id").fetchone()
            account = r["id"] if r else new_account(con, "My account", C.NY.key)
        else:
            acc = account_(con, a["account"])
            if acc["paper"]:
                bad("The paper account fills itself. Pick another account.")
            account = acc["id"]
        sig = json.dumps([account, [[s["sym"], w] for s, w in x["parts"]], x["side"], x["qty"], x["entry"], x["exit"], x["given"]])
        last = C.kv(con, "last_add", {})
        if not a.get("key") and last.get("sig") == sig and time.time() - last.get("at", 0) < 10:
            return {"msg": "That trade was already added.", "id": last["id"]}
        rows = typed_fills(x, secrets.token_hex(8))
        room(con, len(rows))
        add_fills(con, account, None, rows, "manual", C.NY.key)
        C.rebuild(con, account)
        tid = con.execute("SELECT MIN(id) i FROM fills WHERE account=? AND grp=?", (account, rows[0]["grp"])).fetchone()["i"]
        if new:
            t = find(C.load(con, no_news), tid)
            if t.get("legs") and len(x["parts"]) < 2:  # it became the next leg of a spread that is here already: add to what was written, never over it
                for k in ("why", "note"):
                    new[k] = "\n\n".join(dict.fromkeys(x for x in (t[k], new.get(k)) if x))[:C.MAX_STORY]
                new = {k: v for k, v in new.items() if k in ("why", "note") or t[k] in (None, "", [])}
            put(con, tid, new)
        C.kv_set(con, "last_add", {"sig": sig, "at": time.time(), "id": tid})
    return {"msg": "Trade added.", "id": tid}


def typed_fills(x, name):
    """The buys and sells behind a trade that was typed in. The legs of a spread share a name (net-NAME-0, -1 ...), so that they stay one trade,
    and its price and charges stand on the first of them."""
    rows, spread = [], len(x["parts"]) > 1
    for i, (sym, side) in enumerate(x["parts"]):
        grp = f"net-{name}-{i}" if spread else f"hand-{name}"
        fee = None if x["fee"] is None else 0.0 if i else x["fee"] if x["exit"] is None else x["fee"] / 2
        rows.append(hand_fill(sym, side, x["qty"], 0.0 if i else x["entry"], *x["in"], fee, "O", grp))
        if x["exit"] is not None:
            rows.append(dict(hand_fill(sym, -side, x["qty"], 0.0 if i else x["exit"], *x["out"], fee, "C", grp), how=nothing_left(sym, x["exit"])))
    return rows


def nothing_left(sym, price):
    """An option that ended at zero ran out. That costs no fee, unlike a sale."""
    return "exp" if sym["kind"] == "opt" and price == 0 else None


def whole(con, t):
    """All fills of a stored trade, oldest number first. One leg of a spread that was typed in as one brings the others."""
    marks = ",".join("?" * len(t["fills"]))
    old = [dict(r) for r in con.execute(f"SELECT * FROM fills WHERE id IN ({marks}) ORDER BY id", [x[0] for x in t["fills"]])]
    name = net_name(old[0]["grp"])
    return [dict(r) for r in con.execute("SELECT * FROM fills WHERE account=? AND grp GLOB ? ORDER BY id", (t["account_id"], f"net-{name}-*"))] if name else old


def net_name(grp):
    m = re.fullmatch(r"net-([0-9a-f]{16})-\d", grp or "")
    return m and m.group(1)


SYM = ("sym", "root", "kind", "label", "expiry", "mult")


def trade_edit(a):
    """Put a typo right in a trade that was typed in. What was written about it stays: the first fill keeps its name."""
    new = written(a)
    with C.writing() as con:
        t = one_trade(con, a.get("id"))
        old = whole(con, t)
        name = net_name(old[0]["grp"])
        if (len(old) > 2 and not name) or any(r["fmt"] != "manual" for r in old):
            bad("Only trades written down by hand can be changed.")
        w = old[0]
        x = typed_trade({**a, "time": a.get("time") or w["wall"][:10 if w["date_only"] else 16]}, [[{k: r[k] for k in SYM}, r["side"]] for r in old if r["oc"] == "O"])
        for sym, _ in x["parts"]:
            point_value(con, sym, a.get("mult"))
        rows = typed_fills(x, name or (w["grp"] or "").removeprefix("hand-") or secrets.token_hex(8))
        room(con, max(0, len(rows) - len(old)))
        for r, f in zip(old, rows):
            con.execute("UPDATE fills SET ts=?,wall=?,zone=?,date_only=?,sym=?,root=?,kind=?,label=?,expiry=?,mult=?,side=?,qty=?,price=?,fee=?,oc=?,grp=?,how=? WHERE id=?",
                        (stamp(f, C.NY.key, C.NY.key), f["wall"], C.NY.key, int(f["date_only"]), f["sym"], f["root"], f["kind"], f["label"], f.get("expiry"), f["mult"],
                         f["side"], f["qty"], f["price"], f["fee"], f["oc"], f["grp"], f.get("how"), r["id"]))
        add_fills(con, t["account_id"], None, rows[len(old):], "manual", C.NY.key)
        for r in old[len(rows):]:
            con.execute("DELETE FROM fills WHERE id=?", (r["id"],))
        C.rebuild(con, t["account_id"])
        if new:
            put(con, old[0]["id"], new)
    return {"msg": "Changed.", "id": old[0]["id"]}


def one_trade(con, tid):
    """One stored trade (for a spread: one leg)."""
    r = con.execute("SELECT data FROM trades WHERE id=?", (ident(tid),)).fetchone()
    return json.loads(r["data"]) if r is not None else bad("That trade is not there any more.")


def trade_close(a):
    with C.writing() as con:
        t = one_trade(con, a.get("id"))
        if not t["open"]:
            bad("That trade is already closed.")
        price = number(a.get("price"), "Price", None if t["kind"] == "fut" else -1)
        now = now_ny()
        if t["kind"] == "opt" and t["expiry"] and not a.get("time") and t["expiry"] < now[:10]:
            now = t["expiry"] + "T16:00:00"
        wall, date_only = when_(a.get("time"), now)
        if C.stamp(wall, C.NY.key, None, date_only) < t["entry_ts"] and not date_only:
            bad("That time is before the trade was opened.")
        fee = None if a.get("fee") in (None, "") else number(a.get("fee"), "Fee")
        old = whole(con, t)
        if net_name(old[0]["grp"]):  # a spread that was typed in as one is closed as one
            if price < 0:
                bad("The price out cannot be below zero.")
            rows = [hand_fill({k: r[k] for k in SYM}, -r["side"], r["qty"], 0.0 if i else price, wall, date_only, 0.0 if i and fee is not None else fee, "C", r["grp"])
                    for i, r in enumerate(old)]
        else:
            first = con.execute("SELECT * FROM fills WHERE id=?", (t["id"],)).fetchone()
            rows = [hand_fill({k: first[k] for k in SYM}, -t["dir"], t["left"], price, wall, date_only, fee, "C", first["grp"])]
        for r in rows:
            r["how"] = nothing_left(r, price)
        room(con, len(rows))
        add_fills(con, t["account_id"], None, rows, "manual", C.NY.key)
        C.rebuild(con, t["account_id"])
    return {"msg": "Trade closed."}


def find(trades, tid):
    """The trade with that number. One leg of a spread brings the whole spread."""
    return next((x for x in trades if x["id"] == tid or any(leg["id"] == tid for leg in x.get("legs") or ())), None) or bad("That trade is not there any more.")


def card(con, t):
    """What a picture of this trade says. The server words it, so a paper or typed-in trade cannot be passed off as something else."""
    if t["open"]:
        return None
    ids = [x[0] for x in t["fills"]]
    fmts = {r["fmt"] for r in con.execute(f"SELECT DISTINCT fmt FROM fills WHERE id IN ({','.join('?' * len(ids))})", ids)}
    paper = con.execute("SELECT paper FROM accounts WHERE id=?", (t["account_id"],)).fetchone()
    source = "Paper trade" if fmts == {"paper"} or paper and paper["paper"] else "Typed in by hand" if fmts & {"manual", "mapped", "mapped_trades"} else "From a broker file"
    long, move = t["dir"] > 0, (t["exit"] - t["entry"]) * t["dir"]
    name = t["root"] if t["kind"] == "fut" else t["symbol"]
    if t.get("legs"):
        good = t["net"]
        result, what = "Made money" if good > 0 else "Lost money" if good < 0 else "Came out even", name
    elif t["kind"] == "fut":
        good = round(move, 4)
        result, what = f"{good:+,.10g} points", f"{name} {'long' if long else 'short'}"
    else:
        good = round(move / t["entry"] * 100, 2) if t["entry"] else 0
        result, what = f"{good:+,.2f}%", f"{name}{'' if long else ', sold'}" if t["kind"] == "opt" else f"{name} {'long' if long else 'short'}"
    d = dt.date.fromisoformat(t["day"])
    px = lambda v: f"{v:,.2f}" if abs(v) >= 1000 or abs(v * 100 - round(v * 100)) < 1e-6 else f"{v:,.4f}"
    day = f"{d:%b} {d.day}, {d.year}"
    foot = day if t.get("legs") else f"In {px(t['entry'])}, out {px(t['exit'])}, {day}"
    return {"from": source, "what": what, "result": result.replace("-", "\u2212", 1) if result[0] == "-" else result, "good": (good > 0) - (good < 0), "foot": foot + (", before fees" if t["fees"] and not t.get("legs") else ""),
            "name": F.my_name() or ""}


def card_title(tid):
    """The words for Discord. Never the dollars, and nothing the member wrote."""
    try:
        with C.reading() as con:
            c = card(con, find(C.load(con, no_news), ident(tid))) or bad("That trade is still open.")
        return f"{c['what']}, {c['result']}, {c['from'].lower()}"
    finally:
        C.let_go()


def trade_delete(a):
    with C.writing() as con:
        t = find(C.load(con, no_news), ident(a.get("id")))
        ids = [x[0] for x in t["fills"]]
        marks = ",".join("?" * len(ids))
        if con.execute(f"SELECT COUNT(*) n FROM fills WHERE id IN ({marks}) AND fmt!='manual'", ids).fetchone()["n"]:
            bad("Only trades added by hand can be deleted. For a file, undo its import.")
        con.execute(f"DELETE FROM fills WHERE id IN ({marks})", ids)
        C.rebuild(con, t["account_id"])
    return {"msg": "Trade deleted."}


def legs(a):
    """Split a spread into its legs, or join legs by hand. Only the grouping changes, never a fill."""
    with C.writing() as con:
        split, joins = C.kv(con, "leg_split", []), C.kv(con, "leg_joins", [])
        by_id = {t["id"]: t for t in C.load(con, no_news)}
        if a.get("split"):
            t = by_id.get(ident(a.get("id")))
            if not t or not t.get("legs"):
                bad("That trade is not a spread.")
            if t.get("one_price"):
                bad("This spread was written down with one price for all its legs, so they cannot be counted apart.")
            keys = [x["key"] for x in t["legs"]]
            joins = [j for j in joins if not set(j) & set(keys)]
            split = list(dict.fromkeys(split + keys))
            msg = "Split into its legs."
        else:
            ids = a.get("join")
            if not isinstance(ids, list) or not 2 <= len(ids) <= 4:
                bad("Pick 2 to 4 option trades to join.")
            picked = []
            for i in dict.fromkeys(ident(i) for i in ids):
                t = by_id.get(i) or bad("One of those trades is not there any more.")
                if t.get("one_price"):
                    bad("A spread that was written down with one price stays as it is.")
                picked += t.get("legs") or [t]
            if not 2 <= len(picked) <= 4 or any(t["kind"] != "opt" for t in picked):
                bad("Pick 2 to 4 option trades to join.")
            if len({(t["account_id"], t["sym"].split()[0]) for t in picked}) > 1:
                bad("Legs need the same account and the same stock or index.")
            keys = [t["key"] for t in picked]
            joins = [j for j in joins if not set(j) & set(keys)] + [keys]
            split = [k for k in split if k not in keys]
            msg = "Joined into one trade."
        if len(split) > 5000 or len(joins) > 2000:
            bad("Too many spreads changed by hand.")
        C.kv_set(con, "leg_split", split)
        C.kv_set(con, "leg_joins", joins)
    return {"msg": msg}


def paper_sync(create=True):
    """The site's own paper trades as one account. Fills already here are left alone, so it can run any number of times."""
    p = F.paper_read()
    if not p:
        if create:
            bad("You have no paper trades yet. Open the Paper trading page first.")
        return 0
    with C.writing() as con:
        acc = con.execute("SELECT * FROM accounts WHERE paper=1").fetchone()
        if acc is None and not create:
            return 0
        aid = acc["id"] if acc else new_account(con, "Paper account", C.NY.key, {}, 1)
        splits = {tuple(x) for x in C.kv(con, "paper_splits", [])} | {(d, t, r) for d, t, r in p.get("splits", [])}
        C.kv_set(con, "paper_splits", sorted(splits))
        have = {r["bid"] for r in con.execute("SELECT bid FROM fills WHERE account=?", (aid,))}
        new, seen = [], {}
        for x in p.get("trades", []):
            key = f"paper|{p.get('resets', 0)}|{x['ts']}|{x['side']}|{x['t']}|{x['sh']:g}|{x['px']:g}"
            seen[key] = seen.get(key, 0) + 1
            bid = f"{key}|{seen[key]}"
            if bid in have:
                continue
            wall = dt.datetime.fromisoformat(x["ts"]).astimezone(C.NY).replace(tzinfo=None).isoformat()  # the server's clock wrote it
            sym = {"sym": x["t"], "root": x["t"], "kind": "stk", "label": x["t"], "mult": 1}
            new.append(dict(hand_fill(sym, 1 if x["side"] == "BUY" else -1, float(x["sh"]), float(x["px"]), wall, 0, 0.0, None,
                                      f"r{p.get('resets', 0)}"), bid=bid))
        if new:
            room(con, len(new))
            add_fills(con, aid, None, new, "paper", C.NY.key)
        C.kv_set(con, "paper_seen", F.paper_file().stat().st_mtime_ns)
        C.rebuild(con, aid)
    return len(new)


def paper_fresh():
    """Before a look: take in new paper trades, only when there is a paper account and the paper file changed."""
    try:
        if not C.path().exists() or not F.paper_file().exists():
            return
        with C.reading() as con:
            if not con.execute("SELECT 1 FROM accounts WHERE paper=1").fetchone() or C.kv(con, "paper_seen") == F.paper_file().stat().st_mtime_ns:
                return
        paper_sync(create=False)
    except ValueError:
        pass  # a full journal still opens


def paper_command(a):
    n = paper_sync()
    return {"msg": f"Paper account is up to date. {n} new fills.", "added": n}


# ------------------------------------------------------------------ what the person adds
def written(a):
    """The words and taps that belong to a trade, checked. Only what was sent is in the answer."""
    new = {}
    if "setup" in a:
        new["setup"] = text_(a["setup"], 40) or None
    if "grade" in a:
        new["grade"] = text_(a["grade"], 2).upper() or None
        if new["grade"] and new["grade"] not in C.GRADES:
            bad("A grade is A+, A, B or C.")
    for k, n, words in (("mistakes", 12, "mistakes"), ("feel", 8, "feelings")):
        if k in a:
            if not isinstance(a[k], list) or len(a[k]) > n:
                bad(f"Pick up to {n} {words}.")
            new[k] = [m for m in dict.fromkeys(text_(m, 40) for m in a[k]) if m]
    if "plan" in a:
        new["plan"] = text_(a["plan"], 10) or None
        if new["plan"] and new["plan"] not in C.PLANS:
            bad("A trade is the plan, your discretion or impulse.")
    for k, what, low in (("stop", "Stop price", None), ("risk", "Risk in dollars", 0), ("target", "Target price", None)):
        if k in a:
            new[k] = None if a[k] in (None, "") else number(a[k], what, low)
    for k, what in (("down", "How far down you were"), ("up", "How far up you were")):
        if k in a:  # dollars; somebody may well type the minus
            new[k] = None if a[k] in (None, "") else abs(number(a[k], what))
    for k in ("why", "note"):
        if k in a:
            new[k] = str(a[k] or "").strip()[:C.MAX_STORY]
    if "link" in a:
        new["link"] = str(a["link"] or "").strip() or None
        if new["link"] and (len(new["link"]) > 400 or not re.fullmatch(r"https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?::\d+)?(?:[/?#][^\s\"'<>\\]*)?", new["link"])):
            bad("Paste the whole link to your picture. It starts with https://")
    return new


def put(con, tid, new, explain=None):
    """Write it on the trade, and on the same trade in other accounts. Returns the trades it went on."""
    if C.path().stat().st_size > C.MAX_FILE:
        bad("Your journal is full. Delete an account you do not need any more.")
    now, t = time.time(), find(C.load(con, no_news), tid)
    for x in t["_g"]:
        r = con.execute("SELECT account,fp FROM fills WHERE id=?", (x["id"],)).fetchone()
        data = {k: x[k] for k in ("setup", "grade", "mistakes", "stop", "risk", "explain") + C.STORY}
        late = set(x["changed_later"])
        done = x["exit_ts"]
        for k in ("setup", "grade", "stop", "risk"):
            if k in new and new[k] != x[k] and done is not None:
                had = x[k] not in (None, "")
                # changing an old answer a day after the trade, or first giving one a day after it came in
                if now - (done if had else max(done, x["added"])) > 86400:
                    late.add(k)
        data.update(new)
        if explain:
            data["explain"] = {**(x["explain"] or {}), **{k: str(v).strip()[:C.MAX_NOTE] for k, v in explain.items() if k in C.RULES}}
        data["late"] = sorted(late)
        con.execute("INSERT OR REPLACE INTO tags VALUES(?,?,?)", (f"{r['account']}:{r['fp']}", x["account_id"], json.dumps(data)))
    used = {k: new[k] for k in ("setup", "grade", "mistakes") if k in new}
    if used:
        C.kv_set(con, "last_used", {**C.kv(con, "last_used", {}), **used})


def tag(a):
    new = written(a)
    with C.writing() as con:
        tid = ident(a.get("id"))
        if a.get("last"):
            new = {**new, **(C.kv(con, "last_used") or bad("Nothing to repeat yet. Tag one trade first."))}
        put(con, tid, new, a.get("explain") if isinstance(a.get("explain"), dict) else None)
        everything = C.load(con)
        t = find(everything, tid)
        return {"msg": "Saved.", "trade": C.shown(t), "checks": C.checks(t, everything)}


def rule_save(a):
    kind = a.get("rule")
    if kind not in C.RULES:
        bad("That rule is not known.")
    p, out = a.get("params") or {}, {}
    if not isinstance(p, dict):
        bad("That rule needs its numbers.")
    if a.get("on"):
        if kind == "max_trades":
            out["n"] = int(number(p.get("n"), "Trades a day", 0))
        elif kind in ("max_loss", "max_risk"):
            out["dollars"] = number(p.get("dollars"), "The amount in dollars", 0)
        elif kind == "stop_after_losses":
            out["n"] = max(1, int(number(p.get("n"), "Losses in a row", 0)))
        elif kind == "min_dte":
            out["days"] = int(number(p.get("days"), "Days to expiry", 0))
        elif kind == "max_size":
            sizes = p.get("sizes")
            if not isinstance(sizes, dict) or len(sizes) > 40:
                bad("Give a biggest size for at least one symbol or group.")
            out["sizes"] = {(k if k in ("futures", "options", "stocks") else text_(k, 12).upper()): number(v, "Size", 0) for k, v in sizes.items() if str(v).strip()}
            if not out["sizes"]:
                bad("Give a biggest size for at least one symbol or group.")
        elif kind == "hours":
            for k in ("from", "to"):
                m = re.fullmatch(r"(\d{1,2}):(\d\d)", str(p.get(k, "")))
                if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
                    bad("Times look like 09:30.")
                out[k] = f"{int(m.group(1)):02d}:{m.group(2)}"
        elif kind == "cooloff":
            out["minutes"] = number(p.get("minutes"), "Minutes", 0)
        elif kind == "news":
            out["mode"] = "smaller" if p.get("mode") == "smaller" else "none"
            if out["mode"] == "smaller":
                out["max"] = number(p.get("max"), "Biggest size on news days", 0)
        elif kind == "setups":
            out["list"] = [s for s in (text_(x, 40) for x in (p.get("list") if isinstance(p.get("list"), list) else [])[:30]) if s]
            if not out["list"]:
                bad("Pick at least one setup.")
        elif kind == "min_grade":
            out["grade"] = p.get("grade") if p.get("grade") in C.GRADES else bad("A grade is A+, A, B or C.")
    now = time.time()
    midnight = C.ny(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    with C.writing() as con:
        if con.execute("SELECT COUNT(*) n FROM rules").fetchone()["n"] >= 500:
            bad("That is a lot of rule changes. Delete everything to start over.")
        old = con.execute("SELECT * FROM rules WHERE kind=? AND stop IS NULL", (kind,)).fetchone()
        ended = con.execute("SELECT MAX(stop) m FROM rules WHERE kind=?", (kind,)).fetchone()["m"]
        if a.get("on"):
            if old and json.loads(old["params"]) == out:
                return {"msg": "No change."}
            if old:
                con.execute("UPDATE rules SET stop=? WHERE id=?", (now, old["id"]))
            start = now if old else max(midnight, ended or 0)  # switched on: from today. Changed: from now, older verdicts stay
            con.execute("INSERT INTO rules(kind,params,start,stop) VALUES(?,?,?,NULL)", (kind, json.dumps(out), start))
            return {"msg": "Rule changed. Trades from before now keep their old verdict." if old else "Rule is on from today."}
        if old:
            con.execute("UPDATE rules SET stop=? WHERE id=?", (now, old["id"]))
        return {"msg": "Rule is off. Old verdicts stay."}


def day_note(a):
    day, text = day_(a.get("day")), str(a.get("text") or "").strip()[:C.MAX_STORY]
    with C.writing() as con:
        if text and C.path().stat().st_size > C.MAX_FILE:
            bad("Your journal is full. Delete an account you do not need any more.")
        if not text:
            con.execute("DELETE FROM notes WHERE day=?", (day,))
        else:
            if con.execute("SELECT COUNT(*) n FROM notes").fetchone()["n"] >= 3000:
                bad("The journal holds up to 3,000 day notes.")
            con.execute("INSERT OR REPLACE INTO notes VALUES(?,?)", (day, text))
    return {"msg": "Saved."}


def lists_save(a):
    with C.writing() as con:
        for k in ("setups", "mistakes", "feelings"):
            if k in a:
                if not isinstance(a[k], list):
                    bad("That list did not arrive.")
                C.kv_set(con, k, [x for x in dict.fromkeys(text_(x, 40) for x in a[k][:100]) if x][:30])
    return {"msg": "Saved."}


def settings_save(a):
    with C.writing() as con:
        if "link_copies" in a:
            C.kv_set(con, "link_copies", bool(a["link_copies"]))
        if "point_values" in a:
            if not isinstance(a["point_values"], dict) or len(a["point_values"]) > 200:
                bad("Point values are a list of symbol and dollars.")
            C.kv_set(con, "point_values", {text_(k, 12).upper(): number(v, "Point value", 0) for k, v in a["point_values"].items() if str(v).strip()})
            C.rebuild_all(con)
    return {"msg": "Saved."}


def delete_all(a):
    if not a.get("token"):
        token = secrets.token_hex(12)
        with C.writing() as con:
            C.kv_set(con, "delete_token", {"t": token, "until": time.time() + 600})
        return {"msg": "This removes every account, trade, note and rule. It cannot be undone. Send the token back with the word DELETE.", "token": token}
    with F.ulock("journal"):
        with C.reading() as con:
            want = C.kv(con, "delete_token") or {}
        if a.get("confirm") != "DELETE" or want.get("t") != a.get("token") or time.time() > want.get("until", 0):
            bad("Not deleted. Start again and type DELETE.")
        for p in (C.path(), C.path().with_name("journal.db-journal")):
            p.unlink(missing_ok=True)
    return {"msg": "Your journal was deleted."}


# ------------------------------------------------------------------ export
def safe_cell(v):
    """A cell that starts like a formula must stay words when the file is opened in a spreadsheet."""
    if v is None:
        return ""
    if isinstance(v, str) and (v.lstrip()[:1] in ("=", "+", "-", "@") or v[:1] in ("\t", "\r", "\n")):
        return "'" + v
    return v


def to_csv(head, rows):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(head)
    for r in rows:
        w.writerow([safe_cell(v) for v in r])
    return out.getvalue()


def export(con, trades):
    names = {r["id"]: r["name"] for r in con.execute("SELECT id,name FROM accounts")}
    cols = ["id", "account", "symbol", "kind", "side", "qty", "entry_time", "exit_time", "day", "entry", "exit", "points", "gross", "fees", "net", "open",
            "held_min", "under", "exp", "strike", "cp", "dte", "ended", "legs", "setup", "decided", "feelings", "grade", "mistakes", "why", "note", "stop", "target", "risk_dollars", "r",
            "down_at_worst", "up_at_best", "link", "verdict", "broken_rules", "explanations", "changed_later"]
    rows = []
    for t in trades:
        s = C.shown(t)
        s.update(decided=C.PLANS.get(t["plan"]), feelings="; ".join(t["feel"]), down_at_worst=t["down"], up_at_best=t["up"], mistakes="; ".join(t["mistakes"]), changed_later="; ".join(t["changed_later"]), broken_rules="; ".join(b["text"] for b in t["broken"]),
                 explanations="; ".join(b["explain"] for b in t["broken"] if b["explain"]),
                 legs="; ".join(f"{x['side']} {x['qty']:g} {x['symbol']}" + ("" if s["one_price"] else f" net {x['net']}") for x in s["legs"] or []))
        rows.append([s[c] for c in cols])
    fills = to_csv(["account", "time_new_york", "symbol", "side", "qty", "price", "fee", "broker_id"],
                   ([names.get(r["account"], "?"), C.ny(r["ts"]).strftime("%Y-%m-%d" if r["date_only"] else "%Y-%m-%d %H:%M:%S"), r["label"],
                     SIDES[r["side"]], r["qty"], r["price"], r["fee"], r["bid"]] for r in con.execute("SELECT * FROM fills ORDER BY ts,id")))
    other = {"accounts": [dict(r) for r in con.execute("SELECT * FROM accounts")], "rules": [dict(r) for r in con.execute("SELECT * FROM rules")],
             "lists": lists(con), "point_values": C.kv(con, "point_values", {}), "link_copies": C.kv(con, "link_copies", True)}
    return [{"name": "trades.csv", "text": to_csv(cols, rows)}, {"name": "fills.csv", "text": fills},
            {"name": "notes.csv", "text": to_csv(["day", "note"], ([r["day"], r["text"]] for r in con.execute("SELECT * FROM notes ORDER BY day")))},
            {"name": "journal.json", "text": json.dumps(other, indent=1)}]


# ------------------------------------------------------------------ views
def accounts_list(con, everything):
    """trades counts what the trade list shows: a spread is one."""
    trades = collections.Counter(t["account_id"] for t in everything)
    fills = dict(con.execute("SELECT account,COUNT(*) FROM fills GROUP BY account").fetchall())
    loose = C.kv(con, "unmatched", {})
    return [{"id": r["id"], "name": r["name"], "tz": r["tz"] or C.NY.key, "tz_set": bool(r["tz"]), "fees": json.loads(r["fees"] or "{}"),
             "fills": fills.get(r["id"], 0), "trades": trades[r["id"]], "paper": bool(r["paper"]), "unmatched": loose.get(str(r["id"]), 0)}
            for r in con.execute("SELECT * FROM accounts ORDER BY id")]


def points(con):
    """Dollars a point for each future: what is known, and what the person said."""
    return {**R.POINT, **C.kv(con, "point_values", {})}


def fold(trades):
    """One row per decision: copies stand behind the first of them."""
    seen, out = set(), []
    for t in trades:
        if id(t["_g"]) not in seen:
            seen.add(id(t["_g"]))
            out.append(t)
    return out


def numbers(con, us):
    """The summary Overview and the statistics page both show."""
    return {**C.summary(us), "rules_on": con.execute("SELECT COUNT(*) n FROM rules WHERE stop IS NULL").fetchone()["n"]}


def view(name, a):
    if name in ("home", "days", "day", "trades", "trade", "stats", "export"):
        paper_fresh()
    if name == "bars":
        with C.reading() as con:
            t = find(C.load(con, no_news), ident(a.get("id")))
        return B.bars(t)  # outside the database: a slow price source must not hold it
    with C.reading() as con:
        if name == "accounts":
            names = {r["id"]: r["name"] for r in con.execute("SELECT id,name FROM accounts")}
            several = C.kv(con, "import_accounts", {})

            def whose(r):
                ids = [i for i in several.get(str(r["id"]), [r["account"]]) if i in names] or [r["account"]]
                first = names.get(ids[0], "?")
                return {"account_id": ids[0], "account_ids": ids, "account": first if len(ids) == 1 else f"{first} and {len(ids) - 1} more"}
            return {"accounts": accounts_list(con, C.load(con, no_news)), "imports": [
                {"id": r["id"], **whose(r), "when": C.ny(r["ts"]).strftime("%Y-%m-%d %H:%M"),
                 "format": r["format"], "label": R.LABEL.get(r["format"], r["format"]), "name": r["name"], "added": r["added"], "repeats": r["repeats"],
                 "skipped": r["skipped"], "undone": bool(r["undone"])} for r in con.execute("SELECT * FROM imports ORDER BY id DESC LIMIT 100")]}
        if name == "settings":
            return {"link_copies": C.kv(con, "link_copies", True), **lists(con), "point_values": C.kv(con, "point_values", {}), "timezones": TIMEZONES,
                    "limits": {"fills": C.MAX_FILLS, "accounts": C.MAX_ACCOUNTS, "note": C.MAX_NOTE, "story": C.MAX_STORY, "file": R.MAX_TEXT}}
        news = C.news_book()
        everything = C.load(con, news)
        if name == "rules":
            on = {r["kind"]: r for r in con.execute("SELECT * FROM rules WHERE stop IS NULL")}
            return {"rules": [{"id": k, "label": C.rule_label(k, json.loads(on[k]["params"]) if k in on else None), "hint": v[1], "on": k in on,
                               "params": json.loads(on[k]["params"]) if k in on else {},
                               "since": C.ny(on[k]["start"]).strftime("%Y-%m-%d") if k in on else None} for k, v in C.RULES.items()],
                    "recent": [C.shown(t, True) for t in [t for t in everything[::-1] if t["verdict"] == "broke"][:20]], **lists(con)}
        if name == "trade":
            t = find(everything, ident(a.get("id")))
            label = {x[0]: C.leg_label(leg) for leg in t.get("legs") or [] for x in leg["fills"]}
            return {"trade": C.shown(t), "lists": lists(con), "last_used": C.kv(con, "last_used"), "checks": C.checks(t, everything), "points": points(con), "card": card(con, t),
                    "fills": [{"time": C.ny(x[5]).strftime("%Y-%m-%d" if x[6] else "%Y-%m-%d %H:%M:%S"), "symbol": label.get(x[0], t["symbol"]),
                               "side": "buy" if x[1] > 0 else "sell", "qty": x[2], "price": x[3], "fee": x[4] if x[7] else None} for x in t["fills"]]}
        if name == "day":
            day = day_(a.get("day"))
            r = con.execute("SELECT text FROM notes WHERE day=?", (day,)).fetchone()
            mine = [t for t in everything if t["day"] == day]
            net = round(sum(t["net"] for t in mine if not t["open"]), 2)
            if a.get("fold"):
                mine = fold(mine)
            return {"day": day, "note": r["text"] if r else "", "net": net, "total": len(mine), "trades": [C.shown(t, True) for t in mine[:300]],
                    "news": news(day), "lists": lists(con), "last_used": C.kv(con, "last_used")}
        if name == "new":
            seen, last = {k: {} for k in ("stk", "opt", "fut", "coin")}, None
            for t in everything[::-1][:400]:
                coin = t["kind"] == "stk" and t["sym"].endswith("-USD")
                k = "coin" if coin else t["kind"]
                last = last or k
                seen[k][t["sym"][:-4] if coin else t["root"] if k == "fut" else t["under"] if k == "opt" else t["sym"]] = 1
            return {"accounts": accounts_list(con, everything), "lists": lists(con), "points": points(con), "kind": last or "stk",
                    "recent": {k: list(v)[:6] for k, v in seen.items()}}
        trades = C.keep(everything, a)
        if name == "export":
            return {"files": export(con, trades)}
        if name == "trades":
            status = a.get("status")
            if status in ("open", "closed"):
                trades = [t for t in trades if t["open"] == (status == "open")]
            if a.get("fold"):
                trades = fold(trades)
            per = max(1, min(200, int(F.num(a.get("per")) or 50)))
            pages = max(1, math.ceil(len(trades) / per))
            page = max(1, min(pages, int(F.num(a.get("page")) or 1)))
            newest = trades[::-1]
            return {"page": page, "pages": pages, "total": len(trades), "trades": [C.shown(t, True) for t in newest[(page - 1) * per:page * per]],
                    "lists": lists(con), "last_used": C.kv(con, "last_used"), "symbols": sorted({t["root"] for t in everything}),
                    "accounts": accounts_list(con, everything), "months": sorted({t["day"][:7] for t in everything}, reverse=True)}
        us = C.units(trades)
        months = sorted({u["day"][:7] for u in us}, reverse=True)
        this_month = C.ny(time.time()).strftime("%Y-%m")
        if name == "days":
            month = str(a.get("month") or (months[0] if months else this_month))[:7]
            notes = {r["day"] for r in con.execute("SELECT day FROM notes")}
            days = {d: [] for d in notes if d.startswith(month)}
            for u in us:
                if u["day"].startswith(month):
                    days.setdefault(u["day"], []).append(u)
            news = C.news_book()
            return {"month": month, "months": months, "accounts": accounts_list(con, everything), "days": [
                {"day": d, "net": round(sum(u["net"] for u in g), 2), "trades": len(g), "wins": sum(u["net"] > 0.005 for u in g),
                 "broke": sum(u["verdict"] == "broke" for u in g), "note": d in notes, "news": news(d)["events"]} for d, g in sorted(days.items())]}
        if name == "stats":
            line = C.curve(us)
            per = {}
            for u in us:
                per[u["day"]] = per.get(u["day"], 0) + 1
            return {"summary": numbers(con, us), "splits": C.splits(us, [t for t in trades if not t["open"]]), "curve": line,
                    "days": [{"day": x["day"], "net": x["net"], "trades": per.get(x["day"], 0)} for x in line],
                    "standouts": C.standouts(us), "costs": C.costs(us), "grid": C.grid(us), "min_group": C.MIN_GROUP, "news_note": news.note}
        # home: its numbers are for a period, the month unless the filters say otherwise
        lo, hi, period = str(a.get("from") or ""), str(a.get("to") or ""), "custom"
        if not lo and not hi:
            period, every = "month", trades
            month = this_month if this_month in months or not months else months[0]
            lo = month + "-01"
            hi = ((dt.date.fromisoformat(lo) + dt.timedelta(days=31)).replace(day=1) - dt.timedelta(days=1)).isoformat()
            trades_now = [t for t in trades if lo <= t["day"] <= hi]
        else:
            trades_now = trades
            every = C.keep(everything, {k: v for k, v in a.items() if k not in ("from", "to")})
            months = sorted({u["day"][:7] for u in C.units(every)}, reverse=True)
        us = C.units(trades_now)
        split = C.splits(us, [])
        return {"empty": not everything, "accounts": accounts_list(con, everything), "lists": lists(con), "last_used": C.kv(con, "last_used"),
                "months": months, "from": lo or None, "to": hi or None, "period": period, "stats": numbers(con, us), "curve": C.curve(us)[-500:],
                "costs": C.costs(us), "grid": C.grid(us), "setups": sorted(split["setup"], key=lambda g: -g["net"]), "weekday": split["weekday"],
                "feel": sorted((g for g in split["feel"] if g["name"] != C.NOT_SAID), key=lambda g: -g["net"]), "plan": [g for g in split["plan"] if g["name"] != C.NOT_SAID], "sat": C.sat(us),
                "standouts": C.standouts(us), "recent": [C.shown(t, True) for t in every[::-1][:10]], "open": [C.shown(t, True) for t in [t for t in every if t["open"]][-50:]],
                "to_tag": sum(1 for u in C.units(every) if not u["setup"])}


COMMANDS = {"import_check": lambda a: check(a)[0], "import_confirm": import_confirm, "import_undo": import_undo, "account_save": account_save,
            "account_delete": account_delete, "trade_add": trade_add, "trade_edit": trade_edit, "trade_close": trade_close, "trade_delete": trade_delete, "legs": legs, "tag": tag,
            "rule_save": rule_save, "day_note": day_note, "lists_save": lists_save, "settings_save": settings_save, "delete_all": delete_all,
            "paper_sync": paper_command}


KEYED = {"trade_add", "trade_close", "account_save", "import_confirm", "paper_sync"}  # these make something new


def once(name, args):
    """The page sends a command again when the connection drops. The same key within 10 minutes gets the first answer."""
    key = args.get("key")
    if name not in KEYED or not isinstance(key, str) or not key or (name == "account_save" and args.get("id") is not None):
        return COMMANDS[name](args)
    key = f"{name}:{key[:64]}"
    with F.ulock("journal_key"):  # a repeat that arrives while the first is still running waits for it
        with C.reading() as con:
            was = C.kv(con, "keys", {}).get(key)
        if was and time.time() - was["at"] < 600:
            return was["out"]
        out = COMMANDS[name](args)
        with C.writing() as con:
            now = time.time()
            keys = {k: v for k, v in C.kv(con, "keys", {}).items() if now - v["at"] < 600}
            keys[key] = {"at": now, "out": out}
            C.kv_set(con, "keys", dict(list(keys.items())[-60:]))
    return out


@F.fn("journal", "Trade journal: import your trades and see what makes and loses you money", "JOURNAL", ticker=False)
def journal(t="", a="", raw="", **kw):
    words = str(a or t or "").strip().lower().split()
    name = words[0] if words else ""
    if F.hosted() and not F.uid():
        bad("Please sign in again.")
    try:
        args = None
        if raw:  # JSON from the page's buttons. Anything typed (JOURNAL DAYS) is no arguments at all
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
            except (ValueError, RecursionError):
                args = None
        args = args if isinstance(args, dict) else None
        if name in COMMANDS:
            if args is None:  # a link or a typed line can never change a journal
                bad("That action only works from the buttons on the journal page.")
            out = {"view": "done", **once(name, args)}
        else:
            defaults = {}
            if name in PAGES:
                name, defaults = PAGES[name]
            elif name == "trades" and args is None:  # the typed word opens the same folded list as Review
                defaults = {"fold": True}
            name = name if name in VIEWS else "home"
            out = {"view": name, **view(name, {**defaults, **kw, **(args or {})})}
    except ValueError as e:
        if type(e) is not ValueError:  # a library's own message could quote what was in a file
            _trouble(e)
        raise
    except Exception as e:
        _trouble(e)
    finally:
        C.let_go()
    return {"title": "JOURNAL", "sub": "", "source": SOURCE, "blocks": [{"type": "x", "x": "journal", **out}]}


def _trouble(e):
    """Note where it broke, never what was in it."""
    tb = e.__traceback__
    while tb and tb.tb_next:
        tb = tb.tb_next
    where = f"{tb.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]} line {tb.tb_lineno}" if tb else "?"
    F.loop_log("journal", RuntimeError(f"{type(e).__name__} in {where}"))
    raise ValueError("The journal could not do that just now. Nothing was changed. Try again in a moment.")


# ------------------------------------------------------------------ news dates: remember the upcoming ones, so past days stay known
def news_job():
    today = C.ny(time.time()).date().isoformat()
    try:
        saved = json.loads(C.news_file().read_text(encoding="utf-8"))
    except Exception:
        saved = {"from": today, "to": "", "days": {}}
    if saved.get("to") == today:
        return
    F.fomc_dates()
    upcoming = F.econ_dates()
    if not upcoming:
        return
    short = {"CPI": "CPI", "PPI": "PPI", "Jobs": "Jobs report"}
    for d, name, *_ in upcoming:
        k = short.get(name.split()[0])
        if k:
            saved["days"][d] = sorted(set(saved["days"].get(d, [])) | {k})
    saved["to"] = today
    F.wjson(C.news_file(), saved)


F.JOBS[:] = [j for j in F.JOBS if j[0] != "journal news dates"] + [("journal news dates", news_job)]
