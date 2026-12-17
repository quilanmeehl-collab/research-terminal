"""Loads settings from settings.txt or .env (next to this file) into os.environ. No secrets live in code."""
import os, pathlib
ROOT = pathlib.Path(__file__).resolve().parent
def load_env():
    for p in (ROOT / "settings.txt", ROOT / ".env"):
        if not p.exists():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if v.strip():
                os.environ[k.strip()] = v.strip()  # the settings file wins, so an edit takes effect without a restart
    return os.environ
def edgar_identity():
    load_env()
    v = os.environ.get("EDGAR_IDENTITY", "").strip()
    if not v or "example.com" in v:
        raise RuntimeError("EDGAR_IDENTITY is not set. Open settings.txt and replace the EDGAR_IDENTITY line with your name and email.")
    return v
