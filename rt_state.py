"""State that must survive a hot reload of rt_functions."""
import threading, contextvars
CACHE = {}
LOCK = threading.Lock()
OBB = {"ready": False, "enabled": True, "pool": None}
USER = contextvars.ContextVar("rt_user", default=None)  # signed-in user id in hosted mode, None on a personal install
