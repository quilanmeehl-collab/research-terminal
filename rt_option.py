"""One option in plain words: what it costs, what the stock has to do, what a quiet day costs, and what it is worth on the way.

Only for options that are bought. Bid and ask come from the same chain as the other option pages. Everything else is worked out with the
Black-Scholes formula from the middle of the two: the volatility behind the price, what one day and one percent do, the table of prices and
dates. Next to the chance the price itself implies stands how often the stock moved that far in as many days during the last five years.

The sums are small functions that take numbers and give numbers back."""
import datetime as dt
import math

import numpy as np

import rt_functions as F

RATE = .04             # short-term interest, it hardly matters for options of a few weeks
NEAR = 12              # strikes offered above and below


# ------------------------------------------------------------------ the sums
def implied(call, spot, strike, years, price):
    """The volatility at which the formula gives this price. None when the price is no more than the option is worth if used at once."""
    if not (price > 0 and years > 0) or price <= F.bs_price(call, spot, strike, years, 1e-4, RATE)[0] + 1e-6 or F.bs_price(call, spot, strike, years, 9., RATE)[0] < price:
        return None
    a, b = 1e-4, 9.
    for _ in range(70):
        m = (a + b) / 2
        a, b = (m, b) if F.bs_price(call, spot, strike, years, m, RATE)[0] < price else (a, m)
    return (a + b) / 2


def chance(call, spot, level, years, iv):
    """Of 100: how likely the stock ends past this level (above for a call, below for a put), as the option's price sees it."""
    if level <= 0:
        return 100. if call else 0.
    d2 = (math.log(spot / level) + (RATE - iv * iv / 2) * years) / (iv * math.sqrt(years))
    return 50 * (1 + math.erf((d2 if call else -d2) / math.sqrt(2)))


def past(closes, days, need):
    """[tries, of 100 that moved at least this far (in %, with its sign) within so many trading days, from close to close]."""
    c = np.asarray(closes, float)
    days = max(1, days)
    if len(c) <= days + 30:
        return None
    r = (c[days:] / c[:-days] - 1) * 100
    return [len(r), round(float((r >= need if need >= 0 else r <= need).mean() * 100))]


def nice_step(x):
    """1, 2, 2.5 or 5 times a power of ten, close to x."""
    p = 10 ** math.floor(math.log10(x))
    return min((k * p for k in (1, 2, 2.5, 5, 10)), key=lambda v: abs(math.log(v / x)))


def ladder(spot, sd, need):
    """Prices for the table, highest first: round steps around today's price, wide enough for a big move, with the break-even price among them."""
    step = nice_step(max(sd * .6, spot * .002))
    mid = round(spot / step) * step
    out = [round(mid + k * step, 6) for k in (4, 3, 2, 1, 0, -1, -2, -3, -4) if mid + k * step > 0]
    if out[-1] - step < need < out[0] + step * 4:
        while need > out[0]:
            out.insert(0, round(out[0] + step, 6))
        while need < out[-1] and out[-1] - step > 0:
            out.append(round(out[-1] - step, 6))
        out = sorted([x for x in out if abs(x - need) > step * .22] + [need], reverse=True)
    return out


def stops(now, exp):
    """The dates of the table: [(label, moment)], from now to the end of the option, four at most."""
    end = F.opt_close(exp)
    left = (end - now).total_seconds()
    out = [("Now", now)]
    if end.date() == now.date():
        half = now + dt.timedelta(seconds=left / 2)
        return out + ([(f"{half.hour % 12 or 12}:{half:%M}", half)] if left > 5400 else []) + [("At the end", end)]
    days, d = [], now.date()
    while d < end.date():
        if F._trading_day(d) and F.opt_close(d.isoformat()) > now:
            days.append(d)
        d += dt.timedelta(days=1)
    pick = days if len(days) <= 2 else [days[round(len(days) / 3)], days[round(len(days) * 2 / 3)]]
    out += [("Today's close" if x == now.date() else f"{x:%b} {x.day}", F.opt_close(x.isoformat())) for x in dict.fromkeys(pick)]
    return out + [("At the end", end)]


def table(call, spot, strike, iv, cost, now, exp, need):
    """What one contract has made or lost at each price on each date, in dollars."""
    end, sd = F.opt_close(exp), spot * iv * math.sqrt(max((F.opt_close(exp) - now).total_seconds(), 900) / 31536000)
    cols = stops(now, exp)
    rows = [{"p": p, "need": p == need, "v": [round(F.bs_price(call, p, strike, max(0., (end - m).total_seconds() / 31536000), iv, RATE)[0] * 100 - cost) for _, m in cols]} for p in ladder(spot, sd, need)]
    return [c for c, _ in cols], rows


# ------------------------------------------------------------------ which option
def read_words(a, side, strike, exp):
    """'C190 2026-12-24', '190C', 'P 185' or the fields of the form."""
    for w in F.args(a):
        x = w.replace("$", "").replace(",", "")
        if len(x) == 10 and x[4] == "-":
            exp = exp or x
        elif x in ("C", "CALL", "P", "PUT"):
            side = side or x[0]
        elif x[:1] in "CP" and F.num(x[1:]):
            side, strike = side or x[0], strike or x[1:]
        elif x[-1:] in "CP" and F.num(x[:-1]):
            side, strike = side or x[-1], strike or x[:-1]
        elif F.num(x):
            strike = strike or x
    return (str(side or "C").upper()[:1] != "P"), F.num(strike), str(exp or "")


def money(v, cents=None):
    cents = abs(v) < 100 and v != int(v) if cents is None else cents
    return ("-" if v < 0 else "") + f"${abs(v):,.{2 if cents else 0}f}"


def build(t, call, strike, exp, now):
    every = F.cached(("exps", t), 3600, lambda: list(F.yft(t).options or []))
    alive = [e for e in sorted(every) if F.opt_close(e) > now]
    if not alive:
        raise ValueError(f"No listed options for {t}.")
    if exp not in alive:
        exp = next((e for e in F.opt_weeks(alive) if (dt.date.fromisoformat(e) - now.date()).days >= 1), alive[-1])
    rows, at = F.cached(("optone", t, exp), 180, lambda: F.opt_rows(t, exp))
    spot, state = F.opt_spot(t), "ok"
    if rows and F.opt_quoted(rows, spot):
        at = F.opt_asof(at)
    else:
        old = F.opt_saved(t)
        mine = [r for r in (old or {}).get("rows", []) if r[0] == exp]
        rows, at, spot, state = (mine, old["at"], old["spot"], "saved") if mine else (rows, at, spot, "rough")
    side = {r[3]: r for r in rows if r[2] == ("C" if call else "P")}
    if not side:
        raise ValueError(f"Yahoo has no {'calls' if call else 'puts'} on {t} for {F.day_text(exp)} right now.")
    strikes = sorted(side)
    k = min(strikes, key=lambda x: abs(x - (strike or spot)))
    _, _, _, _, oi, vol, _, last, bid, ask = side[k]
    two = bid > 0 and ask > 0 and ask >= bid
    mid, pay = ((bid + ask) / 2, ask) if two else (last, last)
    if not pay:
        raise ValueError(f"There is no price for the {k:g} {'call' if call else 'put'} right now. Pick a strike closer to {spot:,.2f}.")
    years, cost = F.opt_years(exp, now), pay * 100
    iv = implied(call, spot, k, years, mid)
    be = k + pay if call else k - pay
    need = (be / spot - 1) * 100
    day, what = F.day_text(exp), f"{t.replace('^', '')} {k:g} {'call' if call else 'put'}"
    today_ = exp == now.date().isoformat()
    n = max(1, sum(F._trading_day(now.date() + dt.timedelta(days=i)) for i in range(1, (dt.date.fromisoformat(exp) - now.date()).days + 1)))
    out = {"t": t, "call": call, "k": k, "exp": exp, "day": day, "what": what, "spot": round(spot, 4), "bid": bid, "ask": ask, "mid": round(mid, 4), "cost": round(cost, 2), "be": round(be, 4), "need": round(need, 2),
           "strikes": [x for x in strikes if x <= k][-NEAR:] + [x for x in strikes if x > k][:NEAR], "exps": [[e, F.day_text(e)] for e in F.opt_buttons(alive, exp, now)], "facts": [], "flags": [], "when": F.opt_when({"at": at, "state": state})}
    way = "above" if call else "below"
    ahead = need > 0 if call else need < 0
    out["say"] = (f"One contract costs {money(cost)}. That is also the most you can lose. To make money {'at the close today' if today_ else f'when it ends on {day}'}, {t.replace('^', '')} has to be {way} {be:,.2f}, "
                  + (f"{abs(need):.1f}% {'higher' if call else 'lower'} than now." if ahead else "and it is there now."))
    if iv:
        v, delta, gamma, _, theta, _ = F.bs_price(call, spot, k, years, iv, RATE)
        worth = lambda s, y=years: F.bs_price(call, s, k, y, iv, RATE)[0] * 100
        daily = worth(spot, max(0., years - 1 / 365)) - v * 100
        out.update(iv=round(iv * 100, 1), delta=round(delta, 2), chance=round(chance(call, spot, be, years, iv)))
        out["cols"], out["rows"] = table(call, spot, k, iv, cost, now, exp, round(be, 4))
        out["facts"] = [["If nothing happens today" if today_ else "A quiet day", round(worth(spot, 0.) - v * 100 if today_ else daily)],
                        [f"If {t.replace('^', '')} rises 1% now", round(worth(spot * 1.01) - v * 100)], [f"If {t.replace('^', '')} falls 1% now", round(worth(spot * .99) - v * 100)]]
        try:
            closes = [float(x) for x in F.daily(t)[0]["close"].dropna()]
            p = past(closes, n, need) if ahead and need else None
        except Exception as e:
            F.loop_log("option past", e)
            p = None
        out["odds"] = f"The price of the option puts the chance at about {out['chance']} of 100." + (
            f" In the last five years {t.replace('^', '')} stood that much {'higher' if call else 'lower'} {'one trading day' if n == 1 else f'{n} trading days'} later on {p[1]} of 100 tries." if p else "")
    else:
        out["odds"] = "It costs about what it is worth if it is used right now, so there is hardly any waiting time to lose in it."
    if two:
        out["facts"].append(["If you sell it back at once", -round((ask - bid) * 100)])
        gap = (ask - bid) / mid * 100
        if gap >= 8:
            out["flags"].append(f"The gap between buying and selling is {gap:.0f}% of the price. A limit order near the middle, {mid:,.2f}, saves part of it.")
    if oi < 100 and vol < 100:
        out["flags"].append(f"Hardly anybody trades this one ({oi:,.0f} open contracts). It can be hard to sell again.")
    if today_:
        out["flags"].append(f"It ends today at {'1:00' if exp in F.PAPER_EARLY else '4:00'} pm. If {t.replace('^', '')} is not {way} {k:g} by then, it is worth nothing.")
    if t.startswith("^"):
        out["flags"].append("Index options pay out in cash, there are no shares to receive. The classic monthly ones (third Friday) stop trading the day before and are settled at that morning's opening prices.")
    else:
        try:
            e = F.earnings_date(t)
            if e and now.date().isoformat() <= e <= exp:
                out["flags"].append(f"{t} reports earnings before it ends ({F.day_text(e)}). The price can jump either way, and options usually get cheaper right after the report, even when you had the direction right.")
        except Exception:
            pass
    return out


@F.fn("option", "One option in plain words: what it costs, what the stock has to do, the chance, and what it is worth at every price on the way", "NVDA OPTION 190C 2027-01-15 · SPY OPTION P600")
def option(t="", a="", side="", strike="", exp="", **kw):
    t0 = F.T(t)
    t = F.OPT_ALIAS.get(t0, t0)
    call, k, e = read_words(a, side, strike, exp)
    now = F.et_now()
    b = build(t, call, k, e, now)
    if t0.endswith("=F") and t0 != t:
        b["first"] = F.fut_say(t0, t, F.fut_gap(t0, b["spot"])[0])
        t = t0
    return {"title": b["what"], "sub": "", "ctx": t, "blocks": [{"type": "x", "x": "option", **b}], "next": [f"{t} OMON {b['exp']}", f"{t} PLAN", "JOURNAL"],
            "source": f"{b['when']} Prices from Yahoo, delayed. The rest is worked out with the Black-Scholes formula at {RATE * 100:g}% interest, without dividends. For learning, not advice."}


F.FAST_OK.add("option")
