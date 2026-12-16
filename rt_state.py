"""State that must survive a hot reload of rt_functions."""
import threading
CACHE = {}
LOCK = threading.Lock()
OBB = {"ready": False, "enabled": True, "pool": None}
