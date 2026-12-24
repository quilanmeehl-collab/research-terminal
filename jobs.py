"""Background jobs for the hosted site, in their own process so page loads never wait on them.

Runs price alerts, filing alerts, morning digests, cache warm-up, the nightly price store and the
insider reader once a minute. The web server starts this file by itself (see watcher() in server.py),
so there is nothing extra to set up. Only one copy can run at a time: it holds data/jobs.lock.
"""
import os
import sys
import time

os.environ["TZ"] = "America/New_York"  # the market's clock, as in server.py
if hasattr(time, "tzset"):
    time.tzset()

import pathlib
import traceback

os.umask(0o077)  # its files are for this user only, like the web server's
ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
(ROOT / "data").mkdir(exist_ok=True)

try:
    import fcntl
except ImportError:  # Windows: the server runs the jobs in a thread instead
    sys.exit(0)

_lock = open(ROOT / "data" / "jobs.lock", "w")
try:
    fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(0)  # another copy is already running

import rt_functions as F  # noqa: E402  (loads settings.txt too)


F.YAHOO_WAIT = max(F.YAHOO_WAIT, 20)  # nobody is waiting for this process, so it can be more patient with Yahoo


def main():
    parent = os.getppid()
    print(f"jobs: started pid {os.getpid()}, parent {parent}", flush=True)
    while True:
        t0 = time.time()
        try:
            F.check_alerts_once()
        except Exception as e:
            try:
                F.loop_log("jobs", e)
            except Exception:
                traceback.print_exc()
        F.beat()  # the web server replaces this process when the sign of life gets old
        if os.getppid() != parent:  # the web worker that started us is gone; its replacement starts a new copy
            print("jobs: parent gone, exiting", flush=True)
            return
        time.sleep(max(5, 60 - (time.time() - t0)))


if __name__ == "__main__":
    main()
