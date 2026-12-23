"""Trade journal: read a broker's file into plain fills. No saving here.

Nobody had a real export to copy from, so every reader goes by column names and says (in SURE) what it assumes.
A reader returns rows of raw text; finish() turns them into numbers, times and symbols the same way for all."""
import csv, io, re, datetime as dt
from zoneinfo import ZoneInfo

MAX_TEXT = 3 * 1024 * 1024
MAX_ROWS = 120_000
NY = "America/New_York"

# ------------------------------------------------------------------ symbols
POINT = {"NQ": 20, "MNQ": 2, "ES": 50, "MES": 5, "YM": 5, "MYM": 0.5, "RTY": 50, "M2K": 5, "CL": 1000, "MCL": 100, "QM": 500,
         "GC": 100, "MGC": 10, "SI": 5000, "SIL": 1000, "HG": 25000, "NG": 10000, "ZB": 1000, "ZN": 1000, "ZF": 1000, "ZT": 2000,
         "6E": 125000, "M6E": 12500, "6B": 62500, "6J": 12500000, "6A": 100000, "BTC": 5, "MBT": 0.1, "ETH": 50, "MET": 0.1}
PROJECTX = {"ENQ": "NQ", "EP": "ES", "CLE": "CL", "GCE": "GC", "SIE": "SI", "CPE": "HG", "NGE": "NG", "USA": "ZB", "TYA": "ZN",
            "FVA": "ZF", "TUA": "ZT", "EU6": "6E", "BP6": "6B", "JY6": "6J", "DA6": "6A"}
MCODE = "FGHJKMNQUVXZ"
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
_ROOTS = "|".join(sorted(POINT, key=len, reverse=True))


def _year(digits, ref_year):
    n = int(digits)
    if len(digits) == 4:
        return n
    if len(digits) == 2:
        return 2000 + n
    y = ref_year - 1  # one digit: the first year from last year on that ends with it
    while y % 10 != n:
        y += 1
    return y


def _fut(root, month, year):
    return {"sym": f"{root}:{year}-{month:02d}" if month else root, "root": root, "kind": "fut",
            "label": f"{root} {MONTHS[month - 1].title()} {year}" if month else root, "mult": POINT.get(root)}


def _opt(und, y, m, d, strike, cp):
    try:
        day = dt.date(y, m, d)
    except ValueError:
        return None
    k = f"{float(strike):g}"
    mult = POINT.get(und[1:]) if und.startswith("/") else 100  # /ES: an option on the future, worth the future's own dollars a point
    return {"sym": f"{und} {day.isoformat()} {k} {cp}", "root": und, "kind": "opt", "mult": mult, "expiry": day.isoformat(),
            "label": f"{und} ${k} {'call' if cp == 'C' else 'put'}, {MONTHS[day.month - 1].title()} {day.day} {day.year}"}


def option(under, cp, strike, expiry):
    """The contract from its four parts. A future that cannot be mistaken for a share (NQ, MES) gets its slash by itself."""
    if under in POINT and under not in SHARES:
        under = "/" + under
    if under.startswith("/") and under[1:] not in POINT:
        return None
    d = dt.date.fromisoformat(expiry)
    return _opt(under, d.year, d.month, d.day, strike, cp)


def parse_option(s):
    s = " ".join(str(s).upper().replace(",", "").split())
    m = re.match(r"^[.\-+]?\s?([A-Z][A-Z0-9.]{0,5}?)\s*(\d{2})(\d{2})(\d{2})([CP])(\d+(?:\.\d+)?)$", s)
    if m:
        u, yy, mm, dd, cp, k = m.groups()
        if len(k) == 8 and "." not in k:
            k = int(k) / 1000
        return _opt(u, 2000 + int(yy), int(mm), int(dd), k, cp)
    # AAPL 19MAR27 150 C   |   AAPL 19 MAR 27 150 CALL
    m = re.match(r"^([A-Z][A-Z0-9.]{0,5}) (\d{1,2}) ?([A-Z]{3}) ?(\d{2}|\d{4}) \$?(\d+(?:\.\d+)?) ?(C|P|CALL|PUT)$", s)
    if m and m.group(3) in MONTHS:
        u, dd, mo, y, k, cp = m.groups()
        return _opt(u, _year(y, 2027), MONTHS.index(mo) + 1, int(dd), k, cp[0])
    # AAPL 03/19/2027 150.00 C   |   AAPL 3/19/2027 CALL $150.00
    m = re.match(r"^([A-Z][A-Z0-9.]{0,5}) (\d{1,2})/(\d{1,2})/(\d{2,4}) (?:\$?(\d+(?:\.\d+)?) (C|P|CALL|PUT)|(C|P|CALL|PUT) \$?(\d+(?:\.\d+)?))$", s)
    if m:
        u, mm, dd, y, k1, c1, c2, k2 = m.groups()
        return _opt(u, _year(y, 2027), int(mm), int(dd), k1 or k2, (c1 or c2)[0])
    # AAPL MAR 19 '27 $150 CALL
    m = re.match(r"^([A-Z][A-Z0-9.]{0,5}) ([A-Z]{3}) (\d{1,2}) '?(\d{2}|\d{4}) \$?(\d+(?:\.\d+)?) (C|P|CALL|PUT)$", s)
    if m and m.group(2) in MONTHS:
        u, mo, dd, y, k, cp = m.groups()
        return _opt(u, _year(y, 2027), MONTHS.index(mo) + 1, int(dd), k, cp[0])
    return None


SHARES = {"ES", "CL", "GC", "SI", "SIL", "HG", "NG", "BTC", "ETH", "MET"}  # roots of futures that are shares or funds too
_HALF = re.compile(r"^[A-Z.]{1,6} (?:\$?\d+(?:\.\d+)? ?(?:C|P|CALLS?|PUTS?)|(?:CALLS?|PUTS?)(?: \$?\d+(?:\.\d+)?)?)$")
_FILL = re.compile(r"^(?:STRIKE|EXP|EXPIRY|EXPIRES|EXPIRING|EXPIRATION|OPTIONS?|CONTRACTS?|WEEKLY|WEEKLIES|ST|ND|RD|TH)$")
_FULL = ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"]


def _month(w):
    return next((i + 1 for i, m in enumerate(_FULL) if len(w) >= 3 and (m.startswith(w) or w == "SEPT" and i == 8)), 0)


def _date(y, m, d, day):
    """That date, or without a year the next one from day on."""
    for x in [y] if y else range(day.year, day.year + 5):
        try:
            z = dt.date(x, m, d)
        except ValueError:
            continue
        if y or z >= day:
            return z
    return None


def _yy(w, day):
    """The year in '27, 27 or 2027, or 0. Only years an option bought that day can have, so that a strike is not taken for one."""
    m = re.fullmatch(r"'?(\d{2}|20\d{2})", w or "")
    n = int(m.group(1)) if m else 0
    n = n + 2000 if 0 < n < 100 else n
    return n if day.year <= n <= day.year + 5 else 0


def read_option(text, day):
    """An option the way people write it down: SPY 600c 1/15, NVDA $190 call Jan 16, TSLA 1/16 400p, SPX 6900p 0DTE. day: the day it was
    traded, a date without a year is the next one from then on. {under, cp, strike, expiry}, None for what is not said. None: not an option.
    The page has the same reader (optRead in journal.js), so that both see the same thing."""
    s = " ".join(str(text or "").upper().replace(",", " ").replace("\u2019", "'").split())
    o = parse_option(s)
    u, exp, k, cp = o["sym"].split() if o else ("", "", "0", "")
    if float(k) > 0 and (re.search(r"\d{6}[CP][\d.]+$", s) or day.isoformat() <= exp and int(exp[:4]) <= day.year + 5):
        return {"under": u, "cp": cp, "strike": float(k), "expiry": exp}
    m = re.match(r"^\$?(/[A-Z0-9]{1,4}|[A-Z]{1,6}(?:\.[A-Z])?)(?=[ $\d])(.*)$", s)
    if not m:
        return None
    glued = re.sub(r"(?<!\d)(\d{1,2})(" + "|".join(MONTHS) + r")(\d{4}|\d{2})(?!\d)", lambda x: f" {MONTHS.index(x.group(2)) + 1}/{x.group(1)}/{x.group(3)} ", m.group(2))
    rest = re.sub(r"(\d)(?=[A-Z])|([A-Z])(?=[$\d])", lambda x: x.group(0) + " ", glued).split()  # 15JAN27 is one date, 600C are two words
    words = [w for w in rest if not _FILL.match(w)]
    exp, cp, dated, nums, months = None, None, False, [], []
    i = 0
    while i < len(words):
        w = words[i]
        d1, d2 = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}|\d{2}))?", w), re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", w)
        if d1 or d2:
            if dated:
                return None
            if d2:
                y, mo, d = (int(x) for x in d2.groups())
            else:
                mo, d, y = int(d1.group(1)), int(d1.group(2)), int(d1.group(3) or 0)
                y = y + 2000 if 0 < y < 100 else y
                if mo > 12 and d <= 12:
                    mo, d = d, mo
            exp, dated = _date(y, mo, d, day), True
            if not exp:
                return None
        elif w == "0" and words[i + 1:i + 2] == ["DTE"]:
            if dated:
                return None
            exp, dated = day, True
            i += 1
        elif w in ("C", "P", "CALL", "CALLS", "PUT", "PUTS"):
            if cp:
                return None
            cp = w[0] if len(w) > 1 else w.lower()  # small: a letter alone, which only counts next to a number
        elif _month(w):
            months.append(len(nums))
        elif re.fullmatch(r"\$?(?:\d+(?:\.\d+)?|\.\d+)|'\d{2}", w):
            nums.append(w)
        else:
            return None
        i += 1
    if months:
        if dated or len(months) > 1:
            return None
        n, at = months[0], next(_month(w) for w in words if _month(w))
        plain = lambda j: int(nums[j]) if 0 <= j < len(nums) and re.fullmatch(r"\d{1,2}", nums[j]) else 0
        ways = []  # which numbers belong to the date: Jan 15 '27, Jan 15, 15 Jan 27, 15 Jan
        for a, y in ((n, n + 1), (n, None), (n - 1, n), (n - 1, None)):
            year = _yy(nums[y], day) if y is not None and y < len(nums) else 0
            if (y is None or year) and plain(a):
                z = _date(year, at, plain(a), day)
                if z:
                    ways.append((z, [x for j, x in enumerate(nums) if j not in (a, y)]))
        best = next((x for x in ways if len(x[1]) == 1), None) or next((x for x in ways if not x[1]), None)
        if best:
            exp, nums = best
        elif n < len(nums) and re.fullmatch(r"20\d\d", nums[n]):  # Jan 2027: the day is not said
            nums.pop(n)
        else:
            return None
        dated = True
    if len(nums) > 1 or (nums and nums[0].startswith("'")):
        return None
    strike = float(nums[0].lstrip("$")) if nums else None
    if not (cp and (strike or cp.isupper()) or strike and dated) or strike == 0:
        return None
    return {"under": m.group(1), "cp": cp and cp.upper(), "strike": strike, "expiry": exp.isoformat() if exp else None}


def option_gap(o):
    """What an option that was written down leaves open, in words."""
    miss = [w for k, w in (("cp", "call or put"), ("strike", "the strike"), ("expiry", "the expiration date")) if not o[k]]
    return " and ".join(miss) if len(miss) < 3 else ", ".join(miss[:2]) + " and " + miss[2]


def parse_symbol(raw, hint=None, ref_year=2027):
    """{sym, root, kind, label, mult (None = unknown future or contract)} or None if it is not a symbol at all."""
    s = " ".join(str(raw or "").upper().split())
    if not s or len(s) > 60:
        return None
    m = re.match(r"^CON\.F\.US\.([A-Z0-9]+)\.([FGHJKMNQUVXZ])(\d{1,2})$", s)
    if m:
        r = PROJECTX.get(m.group(1), m.group(1))
        return _fut(r, MCODE.index(m.group(2)) + 1, _year(m.group(3), ref_year))
    if ":" in s:
        s = s.split(":", 1)[1].strip()
    slash = s.startswith("/")
    s = s.lstrip("/")
    if ":" in s:  # thinkorswim writes /NQH27:XCME
        s = s.split(":")[0]
    o = parse_option(s)
    if o:
        return o
    if hint == "opt" or _HALF.match(s):  # TSLA 400P: an option without its date, not a stock with a strange name
        return None
    m = re.match(rf"^({_ROOTS})([{MCODE}])(\d{{4}}|\d{{1,2}})$", s)
    if m:
        return _fut(m.group(1), MCODE.index(m.group(2)) + 1, _year(m.group(3), ref_year))
    m = re.match(r"^([A-Z0-9]{1,6}) (\d{2})-(\d{2})$", s)  # NinjaTrader: NQ 03-27
    if m and 1 <= int(m.group(2)) <= 12:
        return _fut(m.group(1), int(m.group(2)), 2000 + int(m.group(3)))
    m = re.match(r"^([A-Z0-9]{1,6}) ([A-Z]{3}) ?(\d{2}|\d{4})$", s)  # NQ MAR27
    if m and m.group(2) in MONTHS and (m.group(1) in POINT or hint == "fut" or slash):
        return _fut(m.group(1), MONTHS.index(m.group(2)) + 1, _year(m.group(3), ref_year))
    m = re.match(r"^([A-Z0-9]{1,6})[12]!$", s)  # TradingView continuous contract
    if m:
        return _fut(m.group(1), 0, 0)
    if s in POINT and (slash or hint == "fut"):
        return _fut(s, 0, 0)
    if hint == "fut" or slash:
        m = re.match(rf"^([A-Z0-9]{{1,5}}?)([{MCODE}])(\d{{1,2}})$", s)
        if m:
            return _fut(m.group(1), MCODE.index(m.group(2)) + 1, _year(m.group(3), ref_year))
        if re.match(r"^[A-Z0-9._]{1,12}$", s):
            return _fut(s, 0, 0)
        return None
    if re.match(r"^[A-Z][A-Z0-9.\- ]{0,11}$", s):
        return {"sym": s, "root": s, "kind": "stk", "label": s, "mult": 1}
    if re.match(r"^[A-Z0-9._]{1,12}$", s) and re.search("[A-Z]", s):  # US100 and friends
        return {"sym": s, "root": s, "kind": "fut", "label": s, "mult": POINT.get(s)}
    return None


# ------------------------------------------------------------------ numbers and times
def num(s, comma=False):
    s = str(s if s is not None else "").strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[\s$€£¥()@+]|USD", "", s.upper())
    if s.startswith("-"):
        neg, s = True, s[1:]
    m = re.match(r"^(\d+)'(\d\d)(\d?)$", s)  # bond prices in 32nds: 117'165
    if m:
        v = int(m.group(1)) + (int(m.group(2)) + (int(m.group(3) or 0) / 8 if m.group(3) != "5" else 0.5)) / 32
    else:
        s = s.replace(".", "").replace(",", ".") if comma else s.replace(",", "")
        if not re.match(r"^(\d+\.?\d*|\.\d+)(E-?\d+)?$", s):
            return None
        v = float(s)
    if v > 1e12:
        return None
    return -v if neg else v


ZONES = {"ET": NY, "CT": "America/Chicago", "MT": "America/Denver", "PT": "America/Los_Angeles", "UTC": 0, "GMT": 0, "Z": 0,
         "EST": -300, "EDT": -240, "CST": -360, "CDT": -300, "MST": -420, "MDT": -360, "PST": -480, "PDT": -420, "CET": 60, "CEST": 120, "BST": 60}


def parse_time(s, order="mdy"):
    """(naive datetime, zone or offset in minutes or None, date only) or None."""
    s = str(s or "").strip().split(" as of ")[0].strip()
    if not s or len(s) > 60:
        return None
    zone = None
    m = re.search(r"\s+([A-Za-z]+/[A-Za-z_]+)$", s)
    if m:
        try:
            ZoneInfo(m.group(1))
            zone, s = m.group(1), s[:m.start()]
        except Exception:
            pass
    m = re.search(r"(?:\s|(?<=\d))\(?(Z|UTC|GMT|EST|EDT|ET|CST|CDT|CT|MST|MDT|MT|PST|PDT|PT|CET|CEST|BST)\)?$", s, re.I)
    if m:
        zone, s = ZONES[m.group(1).upper()], s[:m.start()].strip()
    m = re.search(r"\s?(?:UTC|GMT)?([+-])(\d\d):?(\d\d)$", s)
    if m and re.search(r"\d:\d\d", s[:m.start()]):
        zone = (1 if m.group(1) == "+" else -1) * (int(m.group(2)) * 60 + int(m.group(3)))
        s = s[:m.start()].strip()
    s = re.sub(r"(?<=\d)T(?=\d)", " ", s).replace(";", " ").strip()
    tm = None
    m = re.search(r"(?:\s|,|^)(\d{1,2}):(\d\d)(?::(\d\d)(?:[.:]\d+)?)?\s*([AaPp])?\.?([Mm])?\.?$", s) or re.search(r"\s(\d\d)(\d\d)(\d\d)()()$", s)
    if m:
        h, mi, se = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        if m.group(4):
            h = h % 12 + (12 if m.group(4).upper() == "P" else 0)
        tm, s = (h, mi, se), s[:m.start()]
    s = s.strip().rstrip(",")
    y = mo = d = None
    try:
        if m2 := re.match(r"^(\d{4})[-./](\d{1,2})[-./](\d{1,2})$", s):
            y, mo, d = map(int, m2.groups())
        elif m2 := re.match(r"^(\d{4})(\d\d)(\d\d)$", s):
            y, mo, d = map(int, m2.groups())
        elif m2 := re.match(r"^(\d{1,2})([-./])(\d{1,2})\2(\d{2}|\d{4})$", s):
            a, _, b, y = m2.groups()
            a, b, y = int(a), int(b), int(y) + (2000 if len(y) == 2 else 0)
            if _ == "." and len(m2.group(4)) == 4:  # 04.03.2027 is how day-first countries write it
                mo, d = (b, a) if b <= 12 else (a, b)
            else:
                mo, d = (a, b) if order == "mdy" else (b, a)
        else:
            w = re.match(r"^(\d{1,2})[ -]?([A-Za-z]{3})[A-Za-z]*[ -]?,?\s?'?(\d{2}|\d{4})$", s)
            if w:
                d, name, y = w.groups()
            else:
                w = re.match(r"^([A-Za-z]{3})[A-Za-z]*\.? (\d{1,2}),? (\d{2}|\d{4})$", s)
                if not w:
                    return None
                name, d, y = w.groups()
            mo, d, y = MONTHS.index(name.upper()) + 1, int(d), _year(y, 2027)
        t = dt.datetime(y, mo, d, *(tm or (0, 0, 0)))
    except ValueError:
        return None
    if not 1990 <= t.year <= 2100:
        return None
    return t, zone, tm is None


def epoch(naive, zone, default_tz):
    if isinstance(zone, int):
        return naive.replace(tzinfo=dt.timezone(dt.timedelta(minutes=zone))).timestamp()
    return naive.replace(tzinfo=ZoneInfo(zone or default_tz)).timestamp()


# ------------------------------------------------------------------ tables
def norm(h):
    h = str(h).strip().lower().replace("p&l", "pl").replace("p/l", "pl").replace("b/s", "bs").replace("s / l", "sl").replace("t / p", "tp")
    return re.sub(r"[^a-z0-9]", "", h)


def decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def split(text, delim):
    csv.field_size_limit(20000)
    out = []
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delim, skipinitialspace=True):
            out.append([c.strip() for c in row[:80]])
            if len(out) > MAX_ROWS:
                raise ValueError("That file has too many rows. Export a shorter date range and bring it in piece by piece.")
    except csv.Error:
        raise ValueError("That file has a line that is far too long or broken, so it cannot be read.")
    return out


class Row:
    def __init__(self, idx, cells):
        self.idx, self.cells = idx, cells

    def __call__(self, *names):
        """The first of these columns that has something in it."""
        for n in names:
            for i in self.idx.get(n, ()):
                if i < len(self.cells) and self.cells[i] != "":
                    return self.cells[i]
        return ""

    def nth(self, name, k):
        i = self.idx.get(name, ())
        return self.cells[i[k]] if k < len(i) and i[k] < len(self.cells) else ""


def index(header):
    idx = {}
    for i, h in enumerate(header):
        if not h.startswith("_"):
            idx.setdefault(norm(h), []).append(i)
    for i, h in enumerate(header):  # "_price" style helper columns only count when there is no proper one
        if h.startswith("_") and norm(h) not in idx:
            idx[norm(h)] = [i]
    return idx


def side_of(s):
    s = " ".join(str(s).upper().replace("_", " ").split())
    if s in ("B", "BOT", "BID", "BUY", "BOUGHT", "BTO", "BTC", "LONG", "1") or s.startswith(("BUY", "BOUGHT", "YOU BOUGHT", "BOT ")):
        return 1
    if s in ("S", "SLD", "ASK", "SELL", "SOLD", "SS", "STO", "STC", "SHORT", "-1") or s.startswith(("SELL", "SOLD", "YOU SOLD", "SLD ")):
        return -1
    return 0


def cash_oc(action, side):
    """In stock and option exports a plain "sell" closes something bought earlier; a short sale says so."""
    return oc_of(action) or ("C" if side < 0 and "SHORT" not in action.upper() else None)


def oc_of(s):
    s = " ".join(str(s).upper().replace("_", " ").split())
    if any(w in s for w in ("TO OPEN", "OPENING", "SELL SHORT", "SOLD SHORT")) or s in ("BTO", "STO", "O"):
        return "O"
    if any(w in s for w in ("TO CLOSE", "CLOSING", "TO COVER")) or s in ("BTC", "STC", "C"):
        return "C"
    return None


class Out:
    def __init__(self):
        self.fills, self.skipped, self.problems, self.warned = [], {}, [], set()

    def skip(self, why):
        self.skipped[why] = self.skipped.get(why, 0) + 1

    def problem(self, line, why):
        if len(self.problems) < 12:
            self.problems.append(f"Row {line}: {why}")
        self.skip("rows that could not be read")

    def fill(self, line, symbol, side, qty, price, time, fee=None, bid=None, hint=None, mult=None, oc=None, pair=None, how=None):
        self.fills.append(dict(line=line, symbol=symbol, side=side, qty=qty, price=price, time=time, fee=fee, bid=bid or None,
                               hint=hint, mult=mult, oc=oc, pair=pair, how=how, say=None))


def pair(out, line, symbol, direction, qty, entry_t, entry_px, exit_t, exit_px, fee=None, ids=(None, None), hint=None):
    """A finished trade in one row becomes two fills. The fee is for the whole trade, half goes on each."""
    half = None if fee is None else fee / 2
    out.fill(line, symbol, direction, qty, entry_px, entry_t, half, ids[0], hint, oc="O", pair=line)
    out.fill(line, symbol, -direction, qty, exit_px, exit_t, half, ids[1], hint, oc="C", pair=line)


def _n(out, v):
    return num(v, out.comma)


def _abs(out, v):
    x = _n(out, v)
    return None if x is None else abs(x)


def _sum(out, *vals):
    xs = [_n(out, v) for v in vals]
    xs = [x for x in xs if x is not None]
    return sum(xs) if xs else None


def _cost(out, *vals):
    """A charge, however the broker signs it."""
    xs = [_abs(out, v) for v in vals]
    xs = [x for x in xs if x is not None]
    return sum(xs) if xs else None


def _status_ok(out, status, filled):
    """Only what really filled. A canceled order that filled in part still counts that part."""
    st = status.lower()
    if (filled is not None and filled <= 0) or (filled is None and st and ("fill" not in st and "executed" not in st or "unfilled" in st)):
        out.skip("canceled, rejected or not filled")
        return False
    return True


# ------------------------------------------------------------------ one small reader per format
def r_tradovate_fills(out, rows):
    for ln, r in rows:
        q = _abs(out, r("quantity", "qty"))
        out.fill(ln, r("contract", "symbol"), side_of(r("bs", "action")), q, _n(out, r("price")), r("timestamp", "filltime", "date"),
                 _cost(out, r("commission", "fee", "fees")), r("fillid", "id"), "fut")


def r_tradovate_orders(out, rows):
    for ln, r in rows:
        q = _abs(out, r("filledqty"))
        if not _status_ok(out, r("status"), q if q is not None or "filled" in r("status").lower() else 0):
            continue
        out.fill(ln, r("contract", "symbol"), side_of(r("bs", "action")), q or _abs(out, r("quantity", "qty")),
                 _n(out, r("avgfillprice", "avgprice", "decimalfillavg")), r("filltime", "timestamp", "date"),
                 _cost(out, r("commission")), r("orderid"), "fut")


def r_tradovate_perf(out, rows):
    for ln, r in rows:
        bt, st = r("boughttimestamp"), r("soldtimestamp")
        sym, q, bp, sp = r("symbol", "contract"), _abs(out, r("qty", "quantity")), _n(out, r("buyprice")), _n(out, r("sellprice"))
        b, s = parse_time(bt, "mdy"), parse_time(st, "mdy")
        long_ = not (b and s and s[0] < b[0])
        ids = (r("buyfillid"), r("sellfillid"))
        if long_:
            pair(out, ln, sym, 1, q, bt, bp, st, sp, ids=ids, hint="fut")
        else:
            pair(out, ln, sym, -1, q, st, sp, bt, bp, ids=ids[::-1], hint="fut")


def r_ninja_exec(out, rows):
    for ln, r in rows:
        out.fill(ln, r("instrument"), side_of(r("action")), _abs(out, r("quantity", "qty")), _n(out, r("price")), r("time"),
                 _cost(out, r("commission")), r("id"), None, oc={"entry": "O", "exit": "C"}.get(r("ex").lower()))


def r_ninja_trades(out, rows):
    for ln, r in rows:
        d = side_of(r("marketpos"))
        if not d:
            continue
        pair(out, ln, r("instrument"), d, _abs(out, r("qty", "quantity")), r("entrytime"), _n(out, r("entryprice")), r("exittime"),
             _n(out, r("exitprice")), _cost(out, r("commission")))


def r_topstep_trades(out, rows):
    for ln, r in rows:
        d = side_of(r("type", "side"))
        if not d:
            continue
        pair(out, ln, r("contractname", "symbol"), d, _abs(out, r("size", "qty")), r("enteredat"), _n(out, r("entryprice")), r("exitedat"),
             _n(out, r("exitprice")), _cost(out, r("fees"), r("commissions")), hint="fut")


def r_projectx_orders(out, rows):
    for ln, r in rows:
        q = _abs(out, r("size", "filledsize", "qty"))
        if not _status_ok(out, r("status"), None):
            continue
        out.fill(ln, r("contractname", "symbol"), side_of(r("side")), q, _n(out, r("executeprice", "fillprice")), r("filledat", "updatedat"),
                 _cost(out, r("fees")), r("id", "orderid"), "fut")


def r_rithmic(out, rows):
    for ln, r in rows:
        q = _abs(out, r("qtyfilled", "filledqty", "qtytofill"))
        if not _status_ok(out, r("status"), _abs(out, r("qtyfilled", "filledqty"))):
            continue
        out.fill(ln, r("symbol"), side_of(r("buysell", "bs")), q, _n(out, r("avgfillprice", "avgfillpx")),
                 r("updatetimetradingsystem", "updatetime", "filltime", "createtime"), _cost(out, r("commission")), r("ordernumber", "orderid"), "fut")


def r_tradingview(out, rows):
    for ln, r in rows:
        filled = _abs(out, r("filledqty", "qtyfilled"))
        if not _status_ok(out, r("status"), filled):
            continue
        out.fill(ln, r("symbol"), side_of(r("side")), filled or _abs(out, r("qty", "quantity")), _n(out, r("fillprice", "avgfillprice", "avgprice")),
                 r("closingtime", "updatetime", "filltime", "time", "placingtime"), _cost(out, r("commission")), r("orderid"))


def r_ibkr_flex(out, rows):
    for ln, r in rows:
        if r("levelofdetail").upper() in ("ORDER", "CLOSED_LOT", "SYMBOL_SUMMARY", "ASSET_SUMMARY"):
            continue
        asset = r("assetclass").upper()
        if asset == "CASH":
            out.skip("currency conversions")
            continue
        q, sym = _n(out, r("quantity")), r("symbol")
        if asset == "OPT":
            sym = (r("underlyingsymbol") + " " + (r("expiry")[2:] if len(r("expiry")) == 8 else "") + r("putcall")[:1] + r("strike")) if r("expiry") else sym
        side = side_of(r("buysell")) or (0 if q is None else (1 if q > 0 else -1))
        codes = set(r("notescodes", "code").replace(",", ";").split(";"))
        fee = _n(out, r("ibcommission"))
        out.fill(ln, sym, 0 if codes & {"Ep", "A"} and asset == "OPT" else side, None if q is None else abs(q), _n(out, r("tradeprice", "price")),
                 r("datetime") or (r("tradedate") + " " + r("tradetime")).strip(), None if fee is None else -fee,
                 r("ibexecid", "tradeid", "transactionid"), {"OPT": "opt", "FUT": "fut", "FOP": "fut"}.get(asset), _abs(out, r("multiplier")), oc_of(r("openclose", "opencloseindicator")),
                 how="exp" if asset == "OPT" and "Ep" in codes else "asg" if asset == "OPT" and codes & {"A", "Ex"} else None)


def r_ibkr_activity(out, table):
    head, mults = None, {}
    for ln, c in table:
        if len(c) > 2 and c[0] == "Financial Instrument Information":
            if c[1] == "Header":
                head = index(c)
            elif c[1] == "Data" and head:
                r = Row(head, c)
                if _abs(out, r("multiplier")):
                    mults[r("symbol")] = _abs(out, r("multiplier"))
    head = None
    for ln, c in table:
        if len(c) < 3 or c[0] != "Trades":
            continue
        if c[1] == "Header":
            head = index(c)
            continue
        if c[1] != "Data" or not head:
            continue
        r = Row(head, c)
        if r("datadiscriminator") not in ("Order", "Trade", "Execution", ""):
            continue
        asset = r("assetcategory").lower()
        if "forex" in asset:
            out.skip("currency conversions")
            continue
        q = _n(out, r("quantity"))
        fee = _n(out, r("commfee", "commfeeinusd", "commissionfee"))
        codes = set(r("code").split(";"))
        opt = "option" in asset
        out.fill(ln, r("symbol"), 0 if opt and codes & {"Ep", "A"} else (0 if not q else (1 if q > 0 else -1)), None if q is None else abs(q),
                 _n(out, r("tprice")), r("datetime"), None if fee is None else -fee, None, "opt" if opt else "fut" if "future" in asset else None,
                 mults.get(r("symbol")), "O" if "O" in codes else "C" if "C" in codes else None,
                 how="exp" if opt and "Ep" in codes else "asg" if opt and codes & {"A", "Ex"} else None)


def r_schwab(out, rows):
    for ln, r in rows:
        a = r("action")
        low = a.lower()
        if low.startswith(("expired", "assigned", "exchange or exercise", "exercise")) and parse_option(r("symbol")):
            out.fill(ln, r("symbol"), 0, _abs(out, r("quantity")), 0.0, r("date"), None, oc="C", hint="opt", how="exp" if low.startswith("expired") else "asg")
        elif side_of(a) and not low.startswith(("sell to cover tax", "bought (reinvest")):
            out.fill(ln, r("symbol"), side_of(a), _abs(out, r("quantity")), _n(out, r("price")), r("date"), _cost(out, r("feescomm", "feescommissions")), oc=cash_oc(a, side_of(a)))
        elif r("date") and a:
            out.skip("dividends, transfers and other lines that are not trades")


def r_tos(out, rows):
    last = ""
    for ln, r in rows:
        if not any(r.cells):
            break
        last = r("exectime") or last
        kind = r("type").upper()
        q = _n(out, r("qty"))
        sym, hint = r("symbol"), None
        if kind in ("CALL", "PUT"):
            sym, hint = f"{sym} {r('exp')} {r('strike')} {kind}", "opt"
        elif kind == "FUTURE":
            hint = "fut"
        side = side_of(r("side")) or (0 if not q else (1 if q > 0 else -1))
        oc = r("poseffect").upper()
        out.fill(ln, sym, side, None if q is None else abs(q), _n(out, r("price")), last, None, None, hint, None,
                 "O" if "OPEN" in oc else "C" if "CLOSE" in oc else None)


def r_webull(out, rows):
    for ln, r in rows:
        filled = _abs(out, r("filled", "filledqty"))
        if not _status_ok(out, r("status"), filled):
            continue
        out.fill(ln, r("symbol"), side_of(r("side")), filled, _n(out, r("avgprice", "avgfillprice", "price")), r("filledtime", "filltime"), None)


def r_robinhood(out, rows):
    for ln, r in rows:
        code, raw = r("transcode").upper(), r("quantity")
        qty = re.sub(r"[A-Za-z ,]", "", raw)
        desc, sym = " ".join(r("description").split()), r("instrument")
        o = re.search(r"([A-Z][A-Z0-9.]{0,5} \d{1,2}/\d{1,2}/\d{4} (?:Call|Put) \$\d[\d,]*(?:\.\d+)?)", desc)
        con = o.group(1) if o else desc
        if code in ("OEXP", "OASGN", "OEXCS", "OEXER"):
            # an S after the quantity marks a bought option that ran out (closed by selling), a plain number a written one
            side = (-1 if raw.upper().endswith("S") else 1) if code == "OEXP" else 0
            out.fill(ln, con, side, _abs(out, qty), 0.0, r("activitydate"), None, oc="C", hint="opt", how="exp" if code == "OEXP" else "asg")
            continue
        if code in ("SPL", "SPR", "REC", "CONV"):
            if sym:
                out.warned.add(sym.upper())
            out.skip("splits and received shares")
            continue
        if code not in ("BUY", "SELL", "BTO", "STO", "BTC", "STC"):
            if code:
                out.skip("dividends, transfers and other lines that are not trades")
            continue
        opt = code in ("BTO", "STO", "BTC", "STC")
        side = 1 if code in ("BUY", "BTO", "BTC") else -1
        q, px, amt = _abs(out, qty), _n(out, r("price")), _abs(out, r("amount"))
        fee = None
        if q and px is not None and amt is not None:  # the amount is after charges, so the gap is the charge
            value = q * px * (100 if opt else 1)
            gap = (amt - value) * side
            if -0.005 <= gap <= max(1.0, value * 0.01 + q):
                fee = max(0.0, round(gap, 4))
        out.fill(ln, con if opt else sym, side, q, px, r("activitydate"), fee, None, "opt" if opt else None,
                 oc={"BUY": None, "SELL": "C", "BTO": "O", "STO": "O", "BTC": "C", "STC": "C"}[code])


def r_fidelity(out, rows):
    for ln, r in rows:
        a = " ".join(r("action").upper().split())
        sym = r("symbol").strip()
        if a.startswith(("EXPIRED", "ASSIGNED", "EXERCISED")) and parse_option(sym):
            out.fill(ln, sym, 0, _abs(out, r("quantity")), 0.0, r("rundate"), None, oc="C", hint="opt", how="exp" if a.startswith("EXPIRED") else "asg")
        elif a.startswith(("YOU BOUGHT", "YOU SOLD")):
            out.fill(ln, sym, side_of(a), _abs(out, r("quantity")), _n(out, r("price")), r("rundate"),
                     _cost(out, r("commission"), r("fees")), oc=cash_oc(a, side_of(a)))
        elif a:
            out.skip("dividends, transfers and other lines that are not trades")


def r_etrade(out, rows):
    for ln, r in rows:
        a = " ".join(r("transactiontype").upper().split())
        sym = r("symbol")
        if "EXPIR" in a or "ASSIGN" in a or "EXERCISE" in a:
            if parse_option(sym):
                out.fill(ln, sym, 0, _abs(out, r("quantity")), 0.0, r("transactiondate"), None, oc="C", hint="opt", how="exp" if "EXPIR" in a else "asg")
        elif side_of(a):
            out.fill(ln, sym, side_of(a), _abs(out, r("quantity")), _n(out, r("price")), r("transactiondate"), _cost(out, r("commission")), oc=cash_oc(a, side_of(a)))
        elif a:
            out.skip("dividends, transfers and other lines that are not trades")


def r_tastytrade(out, rows):
    for ln, r in rows:
        typ, sub, act = r("type").lower(), r("subtype").lower(), r("action")
        it = r("instrumenttype").lower()
        sym = r("symbol")
        hint = "opt" if "option" in it else "fut" if it == "future" else None
        if "future option" in it:
            out.skip("options on futures (not handled yet)")
            continue
        gone = typ == "receive deliver" and any(w in sub for w in ("expiration", "assignment", "exercise", "cash settled"))
        if gone and hint == "opt":
            out.fill(ln, sym, 0, _abs(out, r("quantity")), 0.0, r("date"), None, oc="C", hint="opt", how="exp" if "expiration" in sub else "asg")
            continue
        side = side_of(act)
        if not side:
            out.skip("money movements and other lines that are not trades")
            continue
        q = _abs(out, r("quantity"))
        m = re.search(r"@\s*(-?[\d,]+(?:\.\d+)?)", r("description"))
        mult = _abs(out, r("multiplier"))
        px = abs(num(m.group(1))) if m else None
        if px is None:
            avg = _abs(out, r("averageprice"))
            px = None if avg is None else avg / (mult or (100 if hint == "opt" else 1))
        out.fill(ln, sym, side, q, px, r("date"), _cost(out, r("commissions"), r("fees")), None, hint, None, oc_of(act))


def r_mt4(out, rows):
    for ln, r in rows:
        d = {"buy": 1, "sell": -1}.get(r("type").lower())
        if not d:
            if r("type"):
                out.skip("balance lines and orders that never filled")
            continue
        if not r("closetime"):
            out.skip("open positions")
            continue
        fee = _sum(out, r("commission"), r("taxes"), r("swap"))
        pair(out, ln, r("item", "symbol"), d, _abs(out, r("size", "volume", "lots")), r("opentime"), _n(out, r.nth("price", 0)), r("closetime"),
             _n(out, r.nth("price", 1) or r("closeprice")), None if fee is None else -fee,
             (r("ticket") + "-in", r("ticket") + "-out") if r("ticket") else (None, None), "fut")


def r_mt5_positions(out, rows):
    for ln, r in rows:
        d = {"buy": 1, "sell": -1}.get(r("type").lower())
        if not d:
            if len([c for c in r.cells if c]) <= 2:  # the next section of the report starts here
                break
            continue
        fee = _sum(out, r("commission"), r("swap"))
        pid = r("position")
        pair(out, ln, r("symbol"), d, _abs(out, r("volume")), r.nth("time", 0), _n(out, r.nth("price", 0)), r.nth("time", 1),
             _n(out, r.nth("price", 1)), None if fee is None else -fee, (pid + "-in", pid + "-out") if pid else (None, None), "fut")


def r_mt5_deals(out, rows):
    for ln, r in rows:
        d = {"buy": 1, "sell": -1}.get(r("type").lower())
        if not d:
            continue
        fee = _sum(out, r("commission"), r("swap"), r("fee"))
        out.fill(ln, r("symbol"), d, _abs(out, r("volume")), _n(out, r("price")), r("time"), None if fee is None else -fee, r("deal"), "fut",
                 oc={"in": "O", "out": "C"}.get(r("direction").lower()))


# key, name, reader, columns that must all be there ("a|b" = either), columns that must not be, what we assume
FORMATS = [
    ("tradovate_perf", "Tradovate Performance", r_tradovate_perf, "symbol buyfillid|buyprice sellprice boughttimestamp soldtimestamp", "",
     "Fairly sure of the columns. Guessing: times are in your computer's zone and there are no fees in this file."),
    ("tradovate_orders", "Tradovate Orders", r_tradovate_orders, "contract bs status filledqty|avgfillprice|avgprice", "",
     "Guessing the column names. Only rows with a filled quantity count. One row per order, so fills are averaged."),
    ("tradovate_fills", "Tradovate Fills", r_tradovate_fills, "contract bs price timestamp|filltime quantity|qty", "status",
     "Fairly sure of Contract, B/S, price and quantity. Guessing the id and fee columns."),
    ("ninja_trades", "NinjaTrader trades", r_ninja_trades, "instrument marketpos entryprice exitprice entrytime exittime", "",
     "Fairly sure. Commission is taken as the total for the trade."),
    ("ninja_exec", "NinjaTrader executions", r_ninja_exec, "instrument action quantity|qty price time ex|position", "",
     "Fairly sure. Commission is taken as per execution."),
    ("topstep_trades", "TopstepX trades", r_topstep_trades, "contractname enteredat exitedat entryprice exitprice size|qty type|side", "",
     "Guessing the column names. Fees and commissions are both counted as charges on top of the price difference."),
    ("projectx_orders", "ProjectX orders", r_projectx_orders, "contractname side status executeprice|fillprice filledat|updatedat", "",
     "Guessing. Bid is read as buy, Ask as sell."),
    ("rithmic", "Rithmic order history", r_rithmic, "symbol buysell|bs avgfillprice|avgfillpx qtyfilled|filledqty status", "filledtime",
     "Guessing the column names."),
    ("tradingview", "TradingView orders", r_tradingview, "symbol side qty|quantity|filledqty fillprice|avgfillprice status", "filledtime",
     "Guessing. Times are read in the zone you pick."),
    ("webull", "Webull orders", r_webull, "symbol side status filled|filledqty avgprice|avgfillprice filledtime", "",
     "Guessing. This file has no fees."),
    ("ibkr_flex", "Interactive Brokers flex trades", r_ibkr_flex, "symbol quantity tradeprice|price buysell datetime|tradedate assetclass|ibcommission", "",
     "Fairly sure of the field names, but a flex query lets you choose columns. Option strike and expiry are guessed."),
    ("schwab", "Schwab transactions", r_schwab, "date action symbol quantity price feescomm|feescommissions amount", "",
     "Fairly sure. Dates only, so time of day is unknown."),
    ("tos", "thinkorswim account statement (Trade History)", r_tos, "exectime side qty poseffect symbol price", "",
     "Fairly sure of the Trade History part. It has no fees, so set a fee per contract on the account."),
    ("robinhood", "Robinhood", r_robinhood, "activitydate instrument transcode quantity price amount", "",
     "Fairly sure of the columns and codes. Dates only, no time of day. A fee is worked out from the gap between price and amount."),
    ("fidelity", "Fidelity", r_fidelity, "rundate action symbol quantity price amount|amountusd", "",
     "Guessing the action wording. Dates only."),
    ("etrade", "E*TRADE", r_etrade, "transactiondate transactiontype symbol quantity price commission", "",
     "Guessing. Dates only."),
    ("tastytrade", "tastytrade", r_tastytrade, "date type action symbol instrumenttype quantity averageprice|value", "",
     "Guessing. Price is read from the description after @ when it is there."),
    ("mt4", "MetaTrader 4 history", r_mt4, "ticket|opentime opentime type size|volume item|symbol closetime price", "",
     "Guessing. Commission, taxes and swap count as charges. Set the point value of each symbol once."),
    ("mt5_positions", "MetaTrader 5 positions", r_mt5_positions, "time position symbol type volume price commission swap", "",
     "Guessing. Set the point value of each symbol once."),
    ("mt5_deals", "MetaTrader 5 deals", r_mt5_deals, "time deal symbol type direction volume price", "",
     "Guessing. Set the point value of each symbol once."),
]
LABEL = {f[0]: f[1] for f in FORMATS} | {"mapped": "Your own columns", "mapped_trades": "Your own list of trades", "ibkr_activity": "Interactive Brokers activity statement", "manual": "Added by hand", "paper": "Paper trades"}
# exit and what follows only make sense where one row is a whole trade, as in most people's own spreadsheets and other journals
MAP_FIELDS = ["date", "time", "symbol", "cp", "strike", "expiry", "side", "qty", "price", "exit", "exit_date", "exit_time", "fee", "setup", "note"]


def _match(cols, need, no):
    return all(any(a in cols for a in part.split("|")) for part in need.split()) and not any(x in cols for x in no.split())


def detect(text):
    """(format key or None, delimiter, table, header row number)"""
    text = text.replace("\x00", "")
    best = None
    for delim in (",", "\t", ";"):
        head = text[:20000]
        if delim not in head:
            continue
        table = list(enumerate(split(text, delim), 1))
        if any(len(c) > 2 and c[0] == "Trades" and c[1] == "Header" for _, c in table):
            return "ibkr_activity", delim, table, 0
        for i, (_, c) in enumerate(table[:200]):
            cols = set(index(c))
            for f in FORMATS:
                if _match(cols, f[3], f[4]):
                    return f[0], delim, table, i
        wide = [len([x for x in c if x]) for _, c in table[:80]]
        score = max(wide, default=0)
        if score >= 3 and (best is None or score > best[0]):
            first = next(i for i, n in enumerate(wide) if n >= max(3, score - 2))
            best = (score, delim, table, first)
    if best:
        return None, best[1], best[2], best[3]
    return None, ",", [], 0


def _comma_decimals(table, delim):
    if delim == ",":
        return False
    for _, c in table[:400]:
        for x in c:
            x = x.strip("$€ -()")
            if re.match(r"^\d{1,3}(\.\d{3})+,\d+$|^\d+,(\d{1,2}|\d{4,})$|^\d{4,},\d+$", x):
                return True
    return False


GUESS = {"time": "time datetime entrytime entrydatetime opentime openedat enteredat timein filltime timestamp executedat exectime opendatetime entrytimestamp",
         "date": "date tradedate entrydate opendate datein dateopened openeddate day opened",
         "symbol": "symbol instrument contract ticker market asset stock pair underlying product",
         "cp": "callput putcall cp pc callorput right optiontype contracttype type", "strike": "strike strikeprice strk",
         "expiry": "expiry expiration expirationdate expirydate exp expdate expires expiring maturity",
         "side": "side action bs buysell direction longshort position type tradetype marketpos",
         "qty": "qty quantity size contracts shares filledqty volume lots amount units positionsize",
         "price": "entryprice entry pricein avgentry avgentryprice averageentry averageentryprice openprice buyprice price fillprice avgprice avgfillprice executionprice",
         "exit": "exitprice exit priceout avgexit avgexitprice averageexit averageexitprice closeprice sellprice",
         "exit_time": "exittime exitdatetime closetime closedat exitedat timeout closedatetime exittimestamp",
         "exit_date": "exitdate closedate dateout dateclosed closeddate closed",
         "fee": "fee fees commission commissions totalfees charges cost",
         "setup": "setup strategy playbook pattern setups strategies tag tags",
         "note": "note notes comment comments journal reason thoughts remarks description"}


def _cp(v):
    m = re.fullmatch(r"(C|P)(?:ALLS?|UTS?)?", str(v or "").strip().upper())
    return m.group(1) if m else ""


def _contract(g):
    """The symbol of a row. A list with columns of its own for call or put, strike and expiration date says SPY, Call, 600, 1/15: one contract."""
    k, cp = num(g("strike")), _cp(g("cp"))
    if not k and not cp:
        return g("symbol")  # the shares in the same list
    end = parse_time(g("expiry"))
    return " ".join(x for x in (g("symbol"), f"{k:g}" if k else "", {"C": "CALL", "P": "PUT"}.get(cp, ""), end[0].date().isoformat() if end else g("expiry")) if x)


def guess_columns(header, rows=()):
    """The likely column for each field, by its name. Without headings: by what stands in the first rows."""
    by = {}
    for h in header:
        if h:
            by.setdefault(norm(h), h)
    out = {k: next((by[a] for a in words.split() if a in by), "") for k, words in GUESS.items()}
    if out["cp"]:  # a column named Type can say call or put, or buy or sell: what stands in it decides
        i = list(header).index(out["cp"])
        cells = [r[i] for r in rows if i < len(r) and r[i]]
        if cells and all(_cp(x) for x in cells):
            out["side"] = "" if out["side"] == out["cp"] else out["side"]
        else:
            out["cp"] = ""
    if out["exit"] and not out["price"]:
        out["exit"] = ""
    if not out["exit"]:
        out["exit_time"] = out["exit_date"] = ""
    if out["time"] and not any(v for k, v in out.items() if k in ("symbol", "side", "qty", "price")):
        for i, h in enumerate(header):
            cells = [r[i] for r in rows if i < len(r) and r[i]]
            if cells and all(side_of(x) for x in cells) and not out["side"]:
                out["side"] = h
    return out


def no_heading(cells):
    """The first row is a trade already: somebody pasted the rows without the line above them."""
    full = [c for c in cells if c]
    return len(full) >= 3 and any(parse_time(c) for c in full) and sum(num(c) is not None for c in full) >= 2


def by_content(names, rows):
    """Columns without names: a time, a symbol and a side give themselves away, the numbers do not."""
    out = {k: "" for k in MAP_FIELDS}
    for i, h in enumerate(names):
        cells = [r[i] for r in rows if i < len(r) and r[i]][:20]
        if not cells:
            continue
        if not out["time"] and all(parse_time(c) for c in cells):
            out["time"] = h
        elif not out["side"] and all(side_of(c) for c in cells):
            out["side"] = h
        elif not out["symbol"] and all(re.search("[A-Za-z]", c) and (parse_symbol(c) or read_option(c, dt.date.today())) for c in cells):
            out["symbol"] = h
    return out


def signature(header):
    return "|".join(norm(h) for h in header if h)


ACCOUNT_COLS = ("account", "accountname", "acct", "accountid", "clientaccountid", "accountnumber")


def mark_accounts(out, table, header_row):
    """Note on each fill which account its row names. header_row(cells) says which rows are column headings."""
    head, of_line = None, {}
    for ln, c in table:
        if header_row(ln, c):
            idx = index(c)
            head = next((idx[n][0] for n in ACCOUNT_COLS if n in idx), None)
        elif head is not None and head < len(c):
            of_line[ln] = c[head]
    for f in out.fills:
        f["acct"] = of_line.get(f["line"], "")


def read(text, answers=None, remembered=None):
    """Everything finish() needs: format, raw fills, what was skipped, and the columns when a mapping is needed."""
    answers = answers or {}
    fmt, delim, table, hi = detect(text)
    out = Out()
    out.comma = _comma_decimals(table, delim)
    header, guess = table[hi][1] if table and fmt != "ibkr_activity" else [], None
    if header and not fmt:
        if no_heading(header):
            names = [f"Column {i}" for i in range(1, max(len(c) for _, c in table[hi:hi + 50]) + 1)]
            table = table[:hi] + [(table[hi][0], names)] + table[hi:]
            header, guess = names, by_content(names, [c for _, c in table[hi + 1:hi + 21]])
        else:
            guess = guess_columns(header, [c for _, c in table[hi + 1:hi + 21]])
    mapping = answers.get("mapping") if isinstance(answers.get("mapping"), dict) else None
    if not mapping and not fmt and remembered:
        mapping = remembered.get(signature(header))
    res = {"format": fmt, "out": out, "columns": [h for h in header if h][:60], "signature": signature(header), "mapping": None, "delim": delim, "guess": guess}
    if mapping and header:
        cols = {h: i for i, h in enumerate(header)}
        mapping = {k: str(v) for k, v in mapping.items() if k in MAP_FIELDS and str(v) in cols}
        if all(mapping.get(k) for k in ("symbol", "qty", "price")) and (mapping.get("time") or mapping.get("date")):
            whole = bool(mapping.get("exit"))  # one row is a finished trade, not one buy or sell
            res.update(format="mapped_trades" if whole else "mapped", mapping=mapping)
            for ln, c in table[hi + 1:]:
                g = lambda k: c[cols[mapping[k]]] if mapping.get(k) and cols[mapping[k]] < len(c) else ""
                q = _n(out, g("qty"))
                side = side_of(g("side")) if mapping.get("side") else (0 if not q else (1 if q > 0 else -1))
                when = g("time") if parse_time(g("time")) else " ".join(x for x in (g("date"), g("time")) if x)
                if not any(c) or not g("symbol"):
                    continue
                what = _contract(g)
                if not side:
                    out.problem(ln, "cannot tell if this was a buy or a sell")
                    continue
                q, fee, px = None if q is None else abs(q), _cost(out, g("fee")), _n(out, g("price"))
                if not whole:
                    out.fill(ln, what, side, q, px, when, fee, oc=oc_of(g("side")))
                    continue
                n, left = len(out.fills), _n(out, g("exit"))
                if left is None:
                    out.fill(ln, what, side, q, px, when, fee, oc="O")
                else:
                    day = g("exit_date") or when.split(" ")[0]
                    end = g("exit_time") if parse_time(g("exit_time")) else f"{day} {g('exit_time')}" if g("exit_time") else g("exit_date") or when
                    a, b = parse_time(when), parse_time(end)
                    if a and b and a[2] != b[2]:  # a time for one half only: the days count
                        when, end = a[0].date().isoformat(), b[0].date().isoformat()
                    pair(out, ln, what, side, q, when, px, end, left, fee)
                said = {k: v for k, v in (("setup", " ".join(g("setup").split())[:40]), ("note", g("note")[:4000])) if v}
                if said:
                    out.fills[n]["say"] = said
            mark_accounts(out, table, lambda ln, c: ln == table[hi][0])
        return res
    if fmt == "ibkr_activity":
        r_ibkr_activity(out, table)
        mark_accounts(out, table, lambda ln, c: len(c) > 1 and c[0] == "Trades" and c[1] == "Header")
    elif fmt:
        idx = index(header)
        next(f for f in FORMATS if f[0] == fmt)[2](out, [(ln, Row(idx, c)) for ln, c in table[hi + 1:] if fmt == "tos" or not _filler(c)])
        mark_accounts(out, table, lambda ln, c: ln == table[hi][0])
    return res


def _filler(cells):
    """An empty line or a totals line under the table."""
    first = next((c for c in cells if c), "")
    return not first or first.lower().startswith(("total", "grand total", "subtotal"))


def finish(res, answers=None):
    """Raw rows into checked fills. Returns (fills, extra) where extra says what still has to be asked."""
    answers = answers or {}
    out = res["out"]
    order = answers.get("dates") if answers.get("dates") in ("mdy", "dmy") else None
    ambiguous = False
    if not order:
        a_big = b_big = seen = False
        for f in out.fills:
            m = re.match(r"^\s*(\d{1,2})[-/](\d{1,2})[-/]\d{2,4}", f["time"] or "") or re.match(r"^\s*(\d{1,2})\.(\d{1,2})\.\d\d(?!\d)", f["time"] or "")
            if m:
                seen = True
                a_big |= int(m.group(1)) > 12
                b_big |= int(m.group(2)) > 12
        order = "dmy" if a_big and not b_big else "mdy"
        ambiguous = seen and not a_big and not b_big and res["delim"] == ";"
    mults = {str(k).upper(): v for k, v in (answers.get("mult") or {}).items()} if isinstance(answers.get("mult"), dict) else {}
    fills, bad = [], set()  # a finished trade whose one half cannot be read is left out whole
    for f in out.fills:
        before = sum(out.skipped.values())
        _check(out, f, order, mults, fills)
        if f["pair"] is not None and sum(out.skipped.values()) > before:
            bad.add(f["pair"])
    if bad:
        fills = [f for f in fills if f["pair"] not in bad]
    if len(fills) > 1 and fills[0]["naive"] > fills[-1]["naive"]:
        fills.reverse()  # newest-first files: rows of the same second go back into the order they happened
    return fills, {"dates_ambiguous": ambiguous, "order": order, "mults": mults}


def _check(out, f, order, mults, fills):
    t = parse_time(f["time"], order)
    if not t:
        if f["symbol"] and (f["qty"] or f["price"]):
            out.problem(f["line"], f"the time '{str(f['time'])[:30]}' was not understood")
        return
    sym = parse_symbol(f["symbol"], f["hint"], t[0].year)
    if not sym and f["hint"] != "fut":
        o = read_option(f["symbol"], t[0].date())
        if o and None in o.values():
            out.problem(f["line"], f"the option '{str(f['symbol'])[:30]}' does not say {option_gap(o)}")
            return
        sym = option(o["under"], o["cp"], o["strike"], o["expiry"]) if o else None
    if not sym:
        out.problem(f["line"], f"the symbol '{str(f['symbol'])[:30]}' was not understood")
        return
    q, p = f["qty"], f["price"]
    if not q or q <= 0 or q > 1e9:
        out.problem(f["line"], "no quantity")
        return
    if p is None or (p < 0 and sym["kind"] != "fut") or (p == 0 and f["side"] and sym["kind"] != "opt") or abs(p) > 1e9:
        out.problem(f["line"], "no price")
        return
    if not f["side"] and f["oc"] != "C":
        out.problem(f["line"], "cannot tell if this was a buy or a sell")
        return
    if sym["mult"] is None:
        sym["mult"] = num(mults.get(sym["root"])) or f["mult"]
    fee = f["fee"]
    if fee is not None and abs(fee) > 1e7:
        fee = None
    bid = str(f["bid"])[:60] if f["bid"] else None
    fills.append(dict(sym, naive=t[0], zone=t[1], date_only=t[2], side=f["side"], qty=round(float(q), 8), price=float(p), fee=fee, bid=bid, oc=f["oc"],
                      symbol=sym["label"], pair=f["pair"], how=f["how"], acct=f.get("acct", ""), say=f["say"]))
