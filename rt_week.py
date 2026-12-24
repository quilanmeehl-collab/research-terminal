"""Weekly moves: how far options price the most traded stocks and funds to go until the end of the week, next to how far they really went.

Made by the background process right after rt_keep has read the option prices (data/week_board.json). The page only reads that file."""
import datetime as dt

import rt_functions as F
import rt_keep as K

FILE = "week_board.json"
NAMES = {"SPY": "S&P 500 fund", "QQQ": "Nasdaq 100 fund", "IWM": "Small companies fund", "SMH": "Chip makers fund", "GLD": "Gold fund", "TLT": "Long US bonds fund", "XLF": "Banks fund", "XLE": "Oil and gas fund",
         "NVDA": "NVIDIA", "TSLA": "Tesla", "AAPL": "Apple", "AMZN": "Amazon", "MSFT": "Microsoft", "META": "Meta", "GOOGL": "Alphabet", "AMD": "AMD", "AVGO": "Broadcom", "PLTR": "Palantir", "NFLX": "Netflix",
         "COIN": "Coinbase", "MSTR": "Strategy", "HOOD": "Robinhood", "SOFI": "SoFi", "SMCI": "Super Micro", "MU": "Micron", "INTC": "Intel", "ORCL": "Oracle", "TSM": "TSMC", "BABA": "Alibaba", "ASTS": "AST SpaceMobile",
         "RKLB": "Rocket Lab", "ARM": "Arm", "CRM": "Salesforce", "UBER": "Uber", "DIS": "Disney", "BA": "Boeing", "JPM": "JPMorgan", "XOM": "ExxonMobil", "F": "Ford", "GME": "GameStop"}
FUNDS = {"SPY", "QQQ", "IWM", "SMH", "GLD", "TLT", "XLF", "XLE"}
YEAR = 252


def trading_days(a, b):
    """How many closes lie after day a, up to and with day b."""
    return sum(F._trading_day(a + dt.timedelta(days=i)) for i in range(1, (b - a).days + 1))


def usual(closes, n, days=YEAR):
    """How far a stock went, up or down in percent, in every stretch of n trading days that began in the last year, smallest first."""
    i0 = max(0, len(closes) - n - days)
    return sorted(abs(closes[i + n] / closes[i] - 1) * 100 for i in range(i0, len(closes) - n) if closes[i] > 0)


def line(t, spot, sd, n, closes):
    """One stock: the move options price in, the one it stayed inside two times in three over the last year, and how often it went further than priced."""
    L = usual(closes, n)
    if len(L) < 120 or not spot or not sd:
        return None
    pct, two3 = sd / spot * 100, L[min(len(L) - 1, int(len(L) * .6827))]
    if two3 <= 0 or not 0 < pct < 100:
        return None
    return {"t": t, "name": NAMES.get(t, ""), "px": round(spot, 2), "pct": round(pct, 2), "pts": round(sd, 2), "usual": round(two3, 2), "x": round(pct / two3, 2), "over": round(sum(v > pct for v in L) / len(L) * 100)}


def closes_of(t):
    df = F.store_daily(t, 2)
    if df is None or len(df) < YEAR + 10:
        df = F.daily(t, 2)[0]
    return [float(x) for x in df["close"].dropna()]


def make():
    rows, week = K.newest(), None
    if not rows:
        return 0
    count = {}
    for r in rows:
        count[r[4]] = count.get(r[4], 0) + 1
    week = max(count, key=count.get)                       # all of them for the same day, or they could not be compared
    d0, out = dt.date.fromisoformat(rows[0][1]), []
    n = trading_days(d0, dt.date.fromisoformat(week))
    for t, _, _, spot, w, sd in rows:
        if w != week or n < 1:
            continue
        try:
            r = line(t, spot, sd, n, closes_of(t))
            if r and t not in FUNDS:
                e = F.earnings_date(t)
                if e and d0.isoformat() <= e <= week:
                    r["earn"] = f"{dt.date.fromisoformat(e):%a}, {dt.date.fromisoformat(e):%b} {int(e[8:])}"
            if r:
                out.append(r)
        except Exception as ex:
            F.loop_log(f"weekly moves {t}", ex)
    if len(out) >= 5:
        F.wjson(F.DATA / FILE, {"day": rows[0][1], "at": max(r[2] or "" for r in rows), "week": week, "n": n, "rows": sorted(out, key=lambda r: -r["pct"])})
    return len(out)


@F.fn("week", "Weekly moves: how far options think the most traded stocks can go until Friday, next to how far they usually go", "WEEK", ticker=False, group="Trade")
def week(t="", a="", **kw):
    d, now = F._gread(FILE, {}), F.et_now()
    if not d.get("rows"):
        return {"title": "WEEK", "sub": "", "blocks": [{"type": "text", "title": "The first numbers are on their way", "text": "This page is made from option prices while the market is open. They come in on the next trading day, a little after 10 in the morning New York time."}], "source": "Yahoo Finance"}
    hh, mm = (int(x) for x in (d["at"] or "15:45").split(":"))
    when = f"{F.day_text(d['day'])}, {(hh - 1) % 12 + 1}:{mm:02d} {'am' if hh < 12 else 'pm'} New York time"
    old = F.opt_close(d["week"]) <= now
    return {"title": "WEEK", "sub": "", "blocks": [{"type": "x", "x": "week", "week": F.day_text(d["week"]), "exp": d["week"], "n": d["n"], "when": when, "old": old, "rows": d["rows"]}], "next": ["PREP", "CAL", "JOURNAL"],
            "source": f"Option prices from Yahoo on {when}. How far they really went: daily closing prices of the last year. For learning, not advice."}


F.FAST_OK.add("week")
