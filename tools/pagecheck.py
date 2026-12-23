"""Opens pages once with real data and says what came back. Run ON THE SERVER, in the research-terminal folder:
    .venv/bin/python tools/pagecheck.py                      the newest pages
    .venv/bin/python tools/pagecheck.py mkt plan:TSLA setup:HIGH
Only reads. It looks as a made-up visitor and removes what that visitor left behind. It never prints a setting.
"""
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
import server as V  # noqa: E402  (loads settings.txt the way the site does, starts nothing)
import rt_functions as F  # noqa: E402

VISITOR = "pagecheck0000"
PAGES = ["plan:NVDA", "plan:NVDA:WEEK", "plan:SPY", "plan:^GSPC", "plan:NQ=F", "plan:MNQ=F:WEEK", "plan:BTC-USD", "prep", "setup:GAPUP", "setup:HIGH:NVDA",
         "journal:home", "rv:NVDA", "breadth", "uvol", "sqz"]


def words(b):
    """What a page of our own drawing holds, in a few words."""
    x = b.get("x")
    if x == "plan":
        mv = b.get("move") or {}
        return (f"{b['sentence']} | {len(b['levels'])} levels, {len(b['bars'])} candles, {len(b['events'])} events, price from {b['asof'] or 'the last close'}"
                + (f", options price {mv['pct']:.1f}%" if mv else "") + (" | MISSING: " + " ".join(b["missing"]) if b["missing"] else ""))
    if x == "prep":
        h = b["halts"]
        return (f"{' '.join(b['line'])} | movers {b['state']}: {len(b['movers']['up'])} up, {len(b['movers']['down'])} down, "
                f"with a reason: {sum(1 for r in b['movers']['up'] + b['movers']['down'] if (r.get('why') or {}).get('k') not in (None, 'wait', 'none'))} | markets {len(b['mk'])} of 9 | "
                f"today {len(b['ev'])} events, reports {[len(g['rows']) for g in b['earn']]} | halts {'NOT LOADED' if h.get('down') else len(h['rows']) + (h.get('more') or 0)}"
                + (" | MISSING: " + ", ".join(b["missing"]) if b["missing"] else ""))
    if x == "setup":
        if b["state"] != "ok":
            return "the numbers are not ready yet (they are worked out in the background after a restart, a few minutes)"
        h = b["h"]["5"]
        return f"{b['stocks']} stocks, {b['since']} to {b['day']}, 5 days later: {h['verdict']} Today: {b['nowN']} stocks show it."
    if x == "journal":
        return "opens" + (", empty as it should be" if b.get("empty") else "")
    return ", ".join(k for k in b if k not in ("type", "x"))[:120]


def look(one):
    name, _, rest = one.partition(":")
    t, _, a = rest.partition(":")
    args = {"a": rest.replace(":", " ")} if name in ("setup", "journal") else {k: v for k, v in (("t", t), ("a", a)) if v}
    t0 = time.time()
    d = V.dispatch(name, args, VISITOR)
    s = time.time() - t0
    if d.get("error"):
        return False, s, d["error"][:300]
    said = [words(b) if b.get("type") == "x" else f"{b.get('type')}" + (f" with {len(b['rows'])} rows" if b.get("rows") is not None else "") for b in d.get("blocks", [])]
    return True, s, (("late notes: " + " ".join(n for n in d["notes"] if "waiting" in n or "No numbers" in n) + " | ") if any("waiting" in n or "No numbers" in n for n in d.get("notes", [])) else "") + "; ".join(said)


if __name__ == "__main__":
    home = F.DATA / "users" / VISITOR
    mine, bad = not home.exists(), 0
    try:
        for p in sys.argv[1:] or PAGES:
            ok, s, say = look(p)
            bad += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {p:18} {s:5.1f}s  {say}", flush=True)
    finally:
        if mine:
            shutil.rmtree(home, ignore_errors=True)
    print(f"{bad} failed. Version {F.app_version()}")
    sys.exit(1 if bad else 0)
