import os
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from fetch_attendance import fetch_all_attendance, save_user_cookies

app = FastAPI(title="Amizone Waterline")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_LOCK = threading.Lock()
_CACHE: Dict[tuple[str, bool], tuple[float, list]] = {}
CACHE_TTL_SECONDS = 30.0
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class AttendanceRequest(BaseModel):
    username: str
    password: Optional[str] = None
    include_date_logs: bool = True
    cookies: Optional[List[Dict[str, Any]]] = None
    user_agent: Optional[str] = None


@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    print("[main.py] -> health() called", flush=True)
    return {"status": "ok"}


@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
def web_app():
    print("[main.py] -> web_app() serving index.html", flush=True)
    with open(os.path.join(BASE_DIR, "index.html"), "r", encoding="utf-8") as f:
        return f.read()


@app.post("/session/save")
def save_session(req: AttendanceRequest):
    username = req.username.strip()
    print(f"[main.py] -> save_session() called for user={username}, has_cookies={bool(req.cookies)}", flush=True)
    if not username:
        print("[main.py] [save_session] Missing username -> 400", flush=True)
        raise HTTPException(status_code=400, detail="Student ID is required.")
    if req.cookies:
        print(f"[main.py] [save_session] Saving {len(req.cookies)} cookies for user={username}", flush=True)
        save_user_cookies(username, req.cookies, req.user_agent)
        _CACHE.pop((username, True), None)
        _CACHE.pop((username, False), None)
    print(f"[main.py] [save_session] Completed for user={username}", flush=True)
    return {"status": "saved", "username": username}


@app.post("/attendance")
def attendance(req: AttendanceRequest):
    username = req.username.strip()
    print(
        f"[main.py] -> attendance() called for user={username}, "
        f"include_date_logs={req.include_date_logs}, has_cookies={bool(req.cookies)}",
        flush=True,
    )
    if not username:
        print("[main.py] [attendance] Missing username -> 400", flush=True)
        raise HTTPException(status_code=400, detail="Student ID is required.")

    if req.cookies:
        print(f"[main.py] [attendance] Updating cookies from request for user={username}", flush=True)
        save_user_cookies(username, req.cookies, req.user_agent)
        _CACHE.pop((username, True), None)
        _CACHE.pop((username, False), None)

    cache_key = (username, req.include_date_logs)
    now = time.monotonic()
    if not req.cookies:
        cached = _CACHE.get(cache_key)
        if cached and (now - cached[0]) <= CACHE_TTL_SECONDS:
            print(f"[main.py] [attendance] Cache HIT for user={username} (age={now - cached[0]:.1f}s)", flush=True)
            return {"count": len(cached[1]), "courses": cached[1], "cached": True}

    print(f"[main.py] [attendance] Cache MISS for user={username}, acquiring _LOCK...", flush=True)
    with _LOCK:
        print(f"[main.py] [attendance] Lock acquired, calling fetch_all_attendance() for user={username}", flush=True)
        try:
            courses = fetch_all_attendance(
                username=username,
                password=req.password,
                include_date_logs=req.include_date_logs,
            )
        except ValueError as exc:
            print(f"[main.py] [attendance] ValueError (401) for user={username}: {exc}", flush=True)
            raise HTTPException(status_code=401, detail=str(exc))
        except Exception as exc:
            print(f"[main.py] [attendance] Unexpected error (500) for user={username}: {exc!r}", flush=True)
            raise HTTPException(status_code=500, detail=str(exc))

    if not courses:
        print(f"[main.py] [attendance] No courses returned for user={username} -> 401", flush=True)
        raise HTTPException(status_code=401, detail="No courses returned.")

    _CACHE[cache_key] = (time.monotonic(), courses)
    print(f"[main.py] [attendance] Returning {len(courses)} courses for user={username}", flush=True)
    return {"count": len(courses), "courses": courses, "cached": False}