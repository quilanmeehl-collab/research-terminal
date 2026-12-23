"""Load test for the hosted terminal. Run ON THE VPS, in the research-terminal folder:
    .venv/bin/python tools/loadtest.py 50          (50 people for 60 seconds)
    .venv/bin/python tools/loadtest.py 400 120     (400 people for 2 minutes)
Makes N test accounts (lt_1, lt_2, ...), has them all browse the busiest pages at once for about a minute,
prints response times and errors, then deletes the test accounts. Talks to 127.0.0.1:8765 directly.
"""
import sys, time, json, random, statistics, threading, subprocess
import requests

N = int(sys.argv[1]) if len(sys.argv) > 1 else 50
DUR = int(sys.argv[2]) if len(sys.argv) > 2 else 60  # seconds each simulated person browses
BASE = "http://127.0.0.1:8765"
PAGES = [("mkt", {}), ("tape", {}), ("quote", {"t": "NVDA"}), ("gp", {"t": "NVDA", "a": "1Y"}), ("des", {"t": "AAPL"}), ("rot", {}),
         ("wl", {}), ("gp", {"t": "TSLA", "a": "6M MACD"}), ("fa", {"t": "MSFT"}), ("fed", {}), ("quote", {"t": "AAPL"}), ("gex", {"t": "SPY"}),
         # 0.17 pages: paper trading, community and learning (read-only views, nothing is bought or posted)
         ("paper", {}), ("leaders", {}), ("ideas", {}), ("lists", {}), ("learn", {}), ("learn", {"a": "A1"}), ("cal", {}), ("score", {"t": "AAPL"}),
         ("dcf", {"t": "MSFT"}),
         # 0.21 pages
         ("prep", {}), ("plan", {"t": "NVDA"}), ("plan", {"t": "NQ=F"}), ("setup", {}), ("journal", {"a": "home"})]
times, errs, lock, PER = [], [], threading.Lock(), []


def user(i):
    s = requests.Session()
    ip = f"10.77.{i // 250}.{i % 250 + 1}"
    s.headers["x-forwarded-for"] = ip
    r = s.post(BASE + "/auth/local/signup", json={"username": f"lt_{i}", "password": "loadtest-pass-1"})
    if r.status_code != 200:
        r = s.post(BASE + "/auth/local/signin", json={"username": f"lt_{i}", "password": "loadtest-pass-1"})
    # The sign-in cookie is marked Secure (the public site is https), so requests will not send it back over
    # plain http to 127.0.0.1 on its own. Send it by hand.
    tok = r.cookies.get("rt_s") or s.cookies.get("rt_s")
    if tok:
        s.cookies.clear()
        s.headers["Cookie"] = "rt_s=" + tok
    end = time.time() + DUR
    while time.time() < end:
        fn, body = random.choice(PAGES)
        t0 = time.time()
        try:
            r = s.post(f"{BASE}/api/fn/{fn}", json=body, timeout=60)
            d = r.json()
            ok = r.status_code == 200 and not d.get("error")
            msg = d.get("error", "")[:80] if not ok else ""
        except Exception as e:
            ok, msg = False, type(e).__name__
        with lock:
            times.append(time.time() - t0)
            PER.append((fn, time.time() - t0))
            if not ok:
                errs.append(f"{fn}: {msg}")
        time.sleep(random.uniform(2, 6))  # a person reading the page


th = [threading.Thread(target=user, args=(i,)) for i in range(N)]
t_start = time.time()
for t in th:
    t.start()
    time.sleep(0.1)
for t in th:
    t.join()
times.sort()
print(f"{N} simulated users, {len(times)} page loads in {time.time() - t_start:.0f}s")
if times:
    print(f"median {statistics.median(times):.2f}s  p90 {times[int(len(times) * .9)]:.2f}s  p99 {times[int(len(times) * .99) - 1]:.2f}s  slowest {times[-1]:.2f}s")
by = {}
for fn_, dt_ in PER:
    by.setdefault(fn_, []).append(dt_)
print("slowest pages (p90):  " + "  ".join(f"{k} {sorted(v)[int(len(v) * .9)]:.1f}s" for k, v in sorted(by.items(), key=lambda kv: -sorted(kv[1])[int(len(kv[1]) * .9)])[:6]))
print(f"errors: {len(errs)} ({100 * len(errs) / max(1, len(times)):.1f}%)")
for e, c in sorted({e: errs.count(e) for e in set(errs)}.items(), key=lambda x: -x[1])[:10]:
    print(f"  {c:4}  {e}")
subprocess.run([sys.executable, "admin.py", "cleanup-loadtest"])
