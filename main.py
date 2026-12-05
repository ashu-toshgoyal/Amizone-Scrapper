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

scrape_lock = threading.Lock()
_CACHE: dict[tuple[str, bool], tuple[float, list]] = {}
CACHE_TTL_SECONDS = 20.0
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


class AttendanceRequest(BaseModel):
    username: str
    include_date_logs: bool = True
    cookies: Optional[List[Dict[str, Any]]] = None
    user_agent: Optional[str] = None


@app.get("/health")
def health():
    return {"status": "ok", "service": "amizone-api"}


@app.get("/", response_class=HTMLResponse)
def web_app():
    index_path = os.path.join(BASE_DIR, "index.html")
    with open(index_path, "r", encoding="utf-8") as f:
        return f.read()


@app.post("/attendance")
def attendance(req: AttendanceRequest):
    username = req.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail="Student ID is required.")

    cache_key = (username, req.include_date_logs)
    has_new_cookies = bool(req.cookies)

    if has_new_cookies:
        save_user_cookies(username, req.cookies, req.user_agent)
        _CACHE.pop(cache_key, None)

    now = time.monotonic()
    if not has_new_cookies:
        cached = _CACHE.get(cache_key)
        if cached and (now - cached[0]) <= CACHE_TTL_SECONDS:
            return {"count": len(cached[1]), "courses": cached[1], "cached": True}

    with scrape_lock:
        try:
            courses = fetch_all_attendance(
                username=username,
                include_date_logs=req.include_date_logs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
        except Exception as exc:
            print(f"[api] Error: {exc!r}", flush=True)
            raise HTTPException(status_code=500, detail=str(exc))

    if not courses:
        raise HTTPException(status_code=401, detail="No courses returned.")

    _CACHE[cache_key] = (time.monotonic(), courses)
    return {"count": len(courses), "courses": courses, "cached": False}