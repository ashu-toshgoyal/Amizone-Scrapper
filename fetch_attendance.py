import json
import math
import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests
from playwright.sync_api import sync_playwright

BASE_URL = "https://s.amizone.net"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "user_data")
DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)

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


def _server_browser_login(username: str, password: str) -> Dict[str, Any]:
    """Runs Chromium inside Render to pass Turnstile and log in any student."""
    print(f"[fetch_attendance.py] -> _server_browser_login() start for user={username}", flush=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--no-zygote",
                "--single-process",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=DEFAULT_UA,
        )
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        page = context.new_page()

        try:
            print(f"[fetch_attendance.py] Navigating to {BASE_URL}/ ...", flush=True)
            page.goto(f"{BASE_URL}/", wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(1500)
            print(f"[fetch_attendance.py] Loaded url={page.url} title={page.title()!r}", flush=True)

            # Target ONLY visible username & password inputs (skip hidden anti-bot fields)
            user_loc = page.locator(
                "input[name='UserName']:visible, input[id*='UserName' i]:visible, input[type='text']:visible"
            ).first
            pass_loc = page.locator(
                "input[name='Password']:visible, input[id*='Password' i]:visible, input[type='password']:visible"
            ).first

            user_loc.wait_for(state="visible", timeout=15000)
            user_loc.click()
            user_loc.fill(username)

            pass_loc.click()
            pass_loc.fill(password)
            print("[fetch_attendance.py] Filled visible username & password", flush=True)

            # Check for Cloudflare Turnstile widget and wait up to 15s for token
            for step in range(30):
                turnstile_state = page.evaluate(
                    """() => {
                        const el = document.querySelector("input[name='cf-turnstile-response']");
                        const iframe = document.querySelector("iframe[src*='challenges.cloudflare.com']");
                        return {
                            hasInput: !!el,
                            tokenLen: el && el.value ? el.value.length : 0,
                            hasIframe: !!iframe
                        };
                    }"""
                )
                if step == 0 or step % 6 == 0:
                    print(f"[fetch_attendance.py] Turnstile check #{step}: {turnstile_state}", flush=True)

                if not turnstile_state["hasInput"] and not turnstile_state["hasIframe"]:
                    break
                if turnstile_state["tokenLen"] > 10:
                    print("[fetch_attendance.py] Turnstile token solved!", flush=True)
                    break

                # If Turnstile checkbox iframe is visible after 3s, try clicking it once
                if step == 6 and turnstile_state["hasIframe"]:
                    try:
                        box = page.locator("iframe[src*='challenges.cloudflare.com']").first.bounding_box()
                        if box:
                            page.mouse.click(box["x"] + 28, box["y"] + box["height"] / 2)
                            print("[fetch_attendance.py] Clicked Turnstile checkbox area", flush=True)
                    except Exception:
                        pass

                page.wait_for_timeout(500)

            submit_loc = page.locator("button[type='submit']:visible, input[type='submit']:visible").first
            print("[fetch_attendance.py] Clicking submit button...", flush=True)
            submit_loc.click()

            # Wait up to 25s for /Home navigation
            page.wait_for_url("**/Home**", timeout=25000)
            page.wait_for_timeout(1500)
            print(f"[fetch_attendance.py] Login succeeded! url={page.url}", flush=True)

            cookies = context.cookies()
            ua = page.evaluate("navigator.userAgent")
            save_user_cookies(username, cookies, ua)
            return {"username": username, "cookies": cookies, "user_agent": ua}

        except Exception as exc:
            snippet = ""
            try:
                lines = [ln.strip() for ln in page.inner_text("body").splitlines() if ln.strip()]
                snippet = " | ".join(lines[:8])
            except Exception:
                pass
            print(f"[fetch_attendance.py] Login failed at url={page.url} | page_text={snippet!r} | err={exc!r}", flush=True)
            if "invalid" in snippet.lower() or "incorrect" in snippet.lower():
                raise ValueError("Invalid Student ID or Password.")
            if "captcha" in snippet.lower() or "verify" in snippet.lower() or "turnstile" in snippet.lower():
                raise ValueError(f"Portal verification blocked login on server ({snippet[:120]}).")
            raise ValueError(f"Amizone login did not complete ({snippet[:140] or page.url}).")
        finally:
            try:
                context.close()
                browser.close()
            except Exception:
                pass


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
    print(f"[fetch_attendance.py] -> _scrape_courses(include_date_logs={include_date_logs})", flush=True)
    endpoints = [
        f"{BASE_URL}/Academics/MyCourses",
        f"{BASE_URL}/Academics/MyCourses/Index",
        f"{BASE_URL}/Home",
    ]
    html = ""
    for url in endpoints:
        r = session.get(url, headers={"X-Requested-With": "XMLHttpRequest"}, timeout=30, allow_redirects=True)
        print(f"[fetch_attendance.py] GET {url} -> status={r.status_code} len={len(r.text)}", flush=True)
        if r.ok and ("course" in r.text.lower() or "attendance" in r.text.lower()):
            if "username" in r.text.lower() and "password" in r.text.lower() and "logout" not in r.text.lower():
                raise ValueError("Session expired on Amizone.")
            html = r.text
            if "<table" in html.lower():
                break

    if not html:
        raise ValueError("Session expired on Amizone.")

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

    print(f"[fetch_attendance.py] Parsed {len(courses)} courses", flush=True)
    return courses


def fetch_all_attendance(
    username: str,
    password: Optional[str] = None,
    include_date_logs: bool = True,
) -> List[Dict[str, Any]]:
    print(f"[fetch_attendance.py] -> fetch_all_attendance(user={username}, has_pass={bool(password)})", flush=True)
    saved = load_user_cookies(username)
    if saved:
        print(f"[fetch_attendance.py] Found saved cookies ({len(saved.get('cookies', []))}) for {username}", flush=True)
        try:
            session = _build_session(saved)
            courses = _scrape_courses(session, include_date_logs=include_date_logs)
            if courses:
                return courses
        except ValueError as e:
            print(f"[fetch_attendance.py] Saved cookies expired/invalid: {e}", flush=True)

    if not password:
        raise ValueError("Please enter your password to sign in.")

    fresh_session_data = _server_browser_login(username, password)
    session = _build_session(fresh_session_data)
    return _scrape_courses(session, include_date_logs=include_date_logs)