"""State that must survive a hot reload of rt_functions."""
import threading, contextvars
CACHE = {}
LOCK = threading.Lock()
OBB = {"ready": False, "enabled": True, "pool": None}
USER = contextvars.ContextVar("rt_user", default=None)  # signed-in user id in hosted mode, None on a personal install
ASOF = contextvars.ContextVar("rt_asof", default=None)  # {"t": oldest fetch time used, "stale": bool} for the freshness badge
KEYLOCKS = {}  # one lock per cache key, so many users asking for the same thing cause one fetch
KEYLOCKS_GUARD = threading.Lock()
FAST = contextvars.ContextVar("rt_fast", default=False)  # this request may take the last copy at once; the page asks again a moment later
CFLY, CFLY_LOCK = {}, threading.Lock()  # (ticker, period) -> Event while one request is downloading it, so others wait for that one
