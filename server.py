"""Research terminal: thin local web server. All functions live in rt_functions.py (hot reloadable).
Run with start_terminal.bat, then open http://127.0.0.1:8765
"""
import importlib, threading, time, math, datetime as dt, pathlib, traceback
import pandas as pd
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool

import rt_config
import rt_state as S
import rt_functions as F

ROOT = pathlib.Path(__file__).resolve().parent
rt_config.load_env()
app = FastAPI(title="Research Terminal")


def clean(o):
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [clean(v) for v in o]
    if isinstance(o, (pd.Timestamp, dt.datetime, dt.date)):
        return None if o is pd.NaT else o.isoformat()
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        try:
            o = o.item()
        except Exception:
            pass
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    try:
        if o is pd.NaT or (not isinstance(o, (str, bytes, bool, int, float)) and pd.isna(o)):
            return None
    except Exception:
        pass
    if isinstance(o, (str, bool, int, float)) or o is None:
        return o
    return str(o)


def dispatch(name, params):
    name = name.lower()
    if name == "_help":
        return {"funcs": [{"name": k.upper(), "desc": v["desc"], "usage": v["usage"], "ticker": v["ticker"], "group": v["group"]}
                          for k, v in F.FUNCS.items() if not v.get("hidden")]}
    f = F.FUNCS.get(name)
    if not f:
        return {"error": f"Unknown function {name.upper()}. Type HELP."}
    try:
        return f["fn"](**params)
    except Exception as e:
        tb = traceback.format_exc(limit=4)
        return {"error": f"{type(e).__name__}: {str(e)[:400]}", "trace": tb[-1200:]}


@app.api_route("/api/fn/{name}", methods=["GET", "POST"])
async def fn(name: str, request: Request):
    params = dict(request.query_params)
    if request.method == "POST":
        try:
            body = await request.json()
            if isinstance(body, dict):
                params.update({k: v for k, v in body.items() if v is not None})
        except Exception:
            pass
    res = await run_in_threadpool(dispatch, name, params)
    return JSONResponse(clean(res), headers={"Cache-Control": "no-store"})


@app.get("/api/_reload")
def reload_functions():
    try:
        importlib.reload(rt_config)
        importlib.reload(F)
        return {"reloaded": True, "functions": sorted(F.FUNCS)}
    except Exception as e:
        return JSONResponse({"reloaded": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]})


@app.get("/api/_status")
def status():
    return {"openbb_ready": S.OBB["ready"], "openbb_enabled": S.OBB["enabled"], "cache_items": len(S.CACHE)}


def watcher():
    while True:
        try:
            F.check_alerts_once()
        except Exception:
            pass
        time.sleep(60)


def preload_openbb():
    try:
        from openbb import obb  # noqa: F401
        S.OBB["ready"] = True
    except Exception:
        S.OBB["enabled"] = False


@app.on_event("startup")
def _start():
    threading.Thread(target=watcher, daemon=True).start()
    threading.Thread(target=preload_openbb, daemon=True).start()


@app.get("/manifest.json")
def manifest():
    return FileResponse(ROOT / "static" / "manifest.json", media_type="application/manifest+json")


@app.get("/icon-{size}.png")
def icon(size: int):
    f = ROOT / "static" / f"icon-{512 if size > 180 else 180}.png"
    return FileResponse(f, media_type="image/png")


@app.get("/apple-touch-icon.png")
@app.get("/apple-touch-icon-precomposed.png")
def touch_icon():
    return FileResponse(ROOT / "static" / "icon-180.png", media_type="image/png")


@app.get("/preview")
def preview(q: str = "", w: int = 390, h: int = 780):
    from fastapi.responses import HTMLResponse
    from urllib.parse import quote
    src = "/" + (("?q=" + quote(q)) if q else "")
    return HTMLResponse(f'<body style="margin:0;background:#333;display:flex;gap:16px;justify-content:center;padding:10px">'
                        f'<iframe src="{src}" style="width:{w}px;height:{h}px;border:0;border-radius:18px"></iframe></body>')


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import uvicorn, webbrowser
    threading.Timer(2.5, lambda: webbrowser.open("http://127.0.0.1:8765")).start()
    print("Research Terminal running at http://127.0.0.1:8765  (close this window to stop)", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
