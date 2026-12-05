import json
import math
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests

BASE_URL = "https://s.amizone.net"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "user_data")
DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# In-memory mirror so sessions survive rapid requests on Render
_MEMORY_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _user_dir(username: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", username.strip())
    path = os.path.join(DATA_DIR, safe)
    os.makedirs(path, exist_ok=True)
    return path


def save_user_cookies(
    username: str,
    cookies: List[Dict[str, Any]],
    user_agent: Optional[str] = None,
) -> None:
    payload = {
        "username": username.strip(),
        "user_agent": user_agent or DEFAULT_UA,
        "cookies": cookies,
    }
    _MEMORY_SESSIONS[username.strip()] = payload
    cookie_file = os.path.join(_user_dir(username), "session_cookies.json")
    with open(cookie_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def load_user_cookies(username: str) -> Optional[Dict[str, Any]]:
    key = username.strip()
    if key in _MEMORY_SESSIONS:
        return _MEMORY_SESSIONS[key]
    cookie_file = os.path.join(_user_dir(key), "session_cookies.json")
    if os.path.exists(cookie_file):
        try:
            with open(cookie_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            _MEMORY_SESSIONS[key] = data
            return data
        except Exception:
            return None
    return None


def _build_session(saved: Optional[Dict[str, Any]] = None) -> cffi_requests.Session:
    session = cffi_requests.Session(impersonate="chrome")
    ua = (saved or {}).get("user_agent") or DEFAULT_UA
    session.headers.update(
        {
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
    )
    if saved:
        for c in saved.get("cookies", []):
            name = c.get("name")
            value = c.get("value")
            if not name or value is None:
                continue
            domain = c.get("domain") or "s.amizone.net"
            path = c.get("path") or "/"
            session.cookies.set(name, value, domain=domain, path=path)
    return session


def _attempt_direct_login(username: str, password: str) -> cffi_requests.Session:
    """Logs in directly with roll number + password when no valid session cookies exist."""
    session = _build_session()
    landing = session.get(f"{BASE_URL}/", timeout=30, allow_redirects=True)
    soup = BeautifulSoup(landing.text, "html.parser")

    form = soup.find("form")
    action = form.get("action") if form and form.get("action") else "/"
    login_url = urljoin(str(landing.url), action)

    payload: Dict[str, str] = {}
    if form:
        for inp in form.find_all("input"):
            name = inp.get("name")
            if name:
                payload[name] = inp.get("value", "")

    # Ensure username & password keys are populated regardless of casing
    user_key = next((k for k in payload if "user" in k.lower()), "UserName")
    pass_key = next((k for k in payload if "pass" in k.lower()), "Password")
    payload[user_key] = username
    payload[pass_key] = password

    resp = session.post(
        login_url,
        data=payload,
        headers={
            "Referer": str(landing.url),
            "Origin": BASE_URL,
            "Content-Type": "application/x-www-form-urlencoded",
        },
        timeout=30,
        allow_redirects=True,
    )

    body_lower = resp.text.lower()
    if "turnstile" in body_lower or "cf-challenge" in body_lower:
        raise ValueError(
            "Amizone requested browser verification (Turnstile) for this login. "
            "Sign in once via the Mac dashboard or browser to sync cookies."
        )

    if "/home" not in str(resp.url).lower() and "logout" not in body_lower and "my courses" not in body_lower:
        raise ValueError("Invalid Roll Number / Password or session expired on Amizone.")

    # Persist newly acquired cookies for this roll number
    exported = [
        {"name": k, "value": v, "domain": "s.amizone.net", "path": "/"}
        for k, v in session.cookies.get_dict().items()
    ]
    if exported:
        save_user_cookies(username, exported, DEFAULT_UA)

    return session


def _parse_int_pair(text: str) -> tuple[int, int]:
    nums = [int(n) for n in re.findall(r"\d+", text or "")]
    if len(nums) >= 2:
        return nums[0], nums[1]
    return 0, 0


def _compute_margins(attended: int, total: int, target: float = 75.0) -> tuple[int, int]:
    if total <= 0:
        return 0, 0
    pct = (attended / total) * 100.0
    if pct >= target:
        can_skip = max(0, math.floor((attended * 100.0 / target) - total))
        return can_skip, 0
    needed = max(0, math.ceil((target * total - 100.0 * attended) / (100.0 - target)))
    return 0, needed


def _fetch_date_logs(session: cffi_requests.Session, detail_url: str) -> List[Dict[str, Any]]:
    try:
        r = session.get(detail_url, headers={"X-Requested-With": "XMLHttpRequest"}, timeout=25)
        if not r.ok:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        logs: List[Dict[str, Any]] = []
        for tr in soup.select("table tbody tr"):
            cols = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(cols) < 3:
                continue
            date_str = next((c for c in cols if re.match(r"\d{2}/\d{2}/\d{4}", c)), cols[0])
            day_str = next(
                (c for c in cols if c.lower()[:3] in {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}),
                "",
            )
            timing_str = next((c for c in cols if ":" in c and ("am" in c.lower() or "pm" in c.lower() or "-" in c)), "")
            row_text = " ".join(cols).lower()
            present = len(re.findall(r"\bpresent\b|\bp\b", row_text))
            absent = len(re.findall(r"\babsent\b|\ba\b", row_text))
            if present == 0 and absent == 0:
                if "absent" in row_text:
                    absent = 1
                elif "present" in row_text:
                    present = 1
            logs.append(
                {
                    "date": date_str,
                    "day": day_str,
                    "timings": timing_str,
                    "present": present,
                    "absent": absent,
                }
            )
        return logs
    except Exception:
        return []


def _scrape_courses(session: cffi_requests.Session, include_date_logs: bool) -> List[Dict[str, Any]]:
    endpoints = [
        f"{BASE_URL}/Academics/MyCourses",
        f"{BASE_URL}/Academics/MyCourses/Index",
        f"{BASE_URL}/Home",
    ]
    html = ""
    for url in endpoints:
        r = session.get(url, headers={"X-Requested-With": "XMLHttpRequest"}, timeout=30, allow_redirects=True)
        if r.ok and ("course" in r.text.lower() or "attendance" in r.text.lower()):
            if "userName" in r.text and "password" in r.text.lower() and "logout" not in r.text.lower():
                raise ValueError("Session expired on Amizone. Please sign in again.")
            html = r.text
            if "<table" in html.lower():
                break

    if not html:
        raise ValueError("Session expired on Amizone. Please sign in again.")

    soup = BeautifulSoup(html, "html.parser")
    courses: List[Dict[str, Any]] = []

    for tr in soup.select("table tbody tr"):
        tds = tr.find_all("td")
        if len(tds) < 4:
            continue
        texts = [td.get_text(" ", strip=True) for td in tds]
        code = texts[0].strip()
        name = texts[1].strip()
        if not code or code.lower() in {"course code", "s.no", "sno"}:
            continue

        attended, total = 0, 0
        for t in texts[2:]:
            if "/" in t:
                a, tot = _parse_int_pair(t)
                if tot > 0:
                    attended, total = a, tot
                    break

        if total == 0:
            nums = [int(x) for t in texts[2:] for x in re.findall(r"^\d+$", t)]
            if len(nums) >= 2 and nums[1] >= nums[0]:
                attended, total = nums[0], nums[1]

        pct = round((attended / total) * 100.0, 2) if total > 0 else 0.0
        can_skip, classes_needed = _compute_margins(attended, total)

        date_logs: List[Dict[str, Any]] = []
        if include_date_logs:
            link = tr.find("a", href=True)
            if link and "javascript" not in link["href"].lower():
                date_logs = _fetch_date_logs(session, urljoin(BASE_URL, link["href"]))

        courses.append(
            {
                "course_code": code,
                "course_name": name,
                "attended": attended,
                "total": total,
                "percentage": pct,
                "can_skip": can_skip,
                "classes_needed": classes_needed,
                "date_logs": date_logs,
            }
        )

    return courses


def fetch_all_attendance(
    username: str,
    password: Optional[str] = None,
    include_date_logs: bool = True,
) -> List[Dict[str, Any]]:
    saved = load_user_cookies(username)
    if saved:
        try:
            session = _build_session(saved)
            courses = _scrape_courses(session, include_date_logs=include_date_logs)
            if courses:
                return courses
        except ValueError:
            if not password:
                raise

    if password:
        session = _attempt_direct_login(username, password)
        return _scrape_courses(session, include_date_logs=include_date_logs)

    raise ValueError("No active session found on server. Enter your password or sign in from your Mac first.")