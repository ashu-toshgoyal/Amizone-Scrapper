import os
import json
import re
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from bs4 import BeautifulSoup
from curl_cffi import requests as cf_requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "user_data")
os.makedirs(DATA_DIR, exist_ok=True)

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def get_cookies_path(username: str) -> str:
    safe_user = "".join(c for c in username if c.isalnum() or c in ("-", "_")) or "default"
    user_dir = os.path.join(DATA_DIR, safe_user)
    os.makedirs(user_dir, exist_ok=True)
    return os.path.join(user_dir, "session_cookies.json")


def save_user_cookies(username: str, cookies: list, user_agent: str = None):
    path = get_cookies_path(username)
    with open(path, "w") as f:
        json.dump(
            {
                "user_id": username,
                "user_agent": user_agent or DEFAULT_UA,
                "cookies": cookies,
                "saved_at": time.time(),
            },
            f,
            indent=2,
        )


def calculate_margin(attended: int, total: int, target: float = 75.0) -> dict:
    if total == 0:
        return {"classes_needed": 0, "can_skip": 0}
    current_pct = (attended / total) * 100
    if current_pct < target:
        return {
            "classes_needed": max(0, math.ceil((0.75 * total - attended) / 0.25)),
            "can_skip": 0,
        }
    return {
        "classes_needed": 0,
        "can_skip": max(0, math.floor((attended / 0.75) - total)),
    }


def get_session(username: str) -> cf_requests.Session:
    cookies_path = get_cookies_path(username)
    if not os.path.exists(cookies_path):
        raise ValueError("No active session found on server. Sign in from your Mac first.")

    with open(cookies_path, "r") as f:
        data = json.load(f)

    s = cf_requests.Session(impersonate="chrome")
    s.headers.update({
        "User-Agent": data.get("user_agent") or DEFAULT_UA,
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://s.amizone.net/Home",
    })
    for c in data.get("cookies", []):
        s.cookies.set(
            c["name"],
            c["value"],
            domain=c.get("domain") or ".amizone.net",
            path=c.get("path") or "/",
        )
    return s


def parse_modal_html(html: str) -> list:
    soup = BeautifulSoup(html, "html.parser")
    logs = []
    for row in soup.select("tbody tr"):
        cols = [c.get_text(strip=True) for c in row.find_all("td")]
        if len(cols) >= 5 and re.match(r"\d{2}/\d{2}/\d{4}", cols[1]):
            date_str = cols[1]
            logs.append({
                "sno": int(cols[0]) if cols[0].isdigit() else cols[0],
                "date": date_str,
                "day": datetime.strptime(date_str, "%d/%m/%Y").strftime("%A"),
                "timings": cols[2],
                "present": int(cols[3]) if cols[3].isdigit() else 0,
                "absent": int(cols[4]) if cols[4].isdigit() else 0,
                "remarks": cols[5] if len(cols) > 5 else "",
            })
    return logs


def _fetch_modal(session: cf_requests.Session, modal_path: str) -> list:
    try:
        r = session.get("https://s.amizone.net" + modal_path, timeout=15)
        if r.status_code == 200:
            return parse_modal_html(r.text)
    except Exception:
        pass
    return []


def fetch_all_attendance(username: str, include_date_logs: bool = True) -> list:
    t0 = time.perf_counter()
    session = get_session(username)

    res = session.get("https://s.amizone.net/Academics/MyCourses", timeout=20)
    if "UserName" in res.text or res.status_code != 200:
        raise ValueError("Session expired on Amizone. Please sign in again.")

    soup = BeautifulSoup(res.text, "html.parser")
    all_courses = []
    modal_jobs = []

    for table in soup.select("table"):
        headers = [th.get_text(strip=True) for th in table.select("th")]
        if "Attendance" not in headers:
            continue

        is_flexi = "Group Name" in headers

        for row in table.select("tbody tr"):
            cols = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            if len(cols) < 6:
                continue

            if is_flexi:
                group_name, course_code, course_name, course_type, att_text = (
                    cols[0], cols[1], cols[2], cols[3], cols[6]
                )
            else:
                group_name, course_code, course_name, course_type, att_text = (
                    "Core", cols[0], cols[1], cols[2], cols[5]
                )

            match = re.search(r"(\d+)\s*/\s*(\d+)\s*\(([\d.]+)\)", att_text)
            attended = int(match.group(1)) if match else 0
            total = int(match.group(2)) if match else 0
            percentage = float(match.group(3)) if match else 0.0
            margin = calculate_margin(attended, total)

            course_idx = len(all_courses)
            if include_date_logs and match:
                btn = row.find_all("td")[-1].find(["a", "button"])
                if btn:
                    href = btn.get("href", "")
                    onclick = btn.get("onclick", "")
                    url_match = re.search(r"(/Academics/[^'\"\s)]+)", href + " " + onclick)
                    if url_match:
                        modal_jobs.append((course_idx, url_match.group(1)))

            all_courses.append({
                "category": group_name,
                "course_code": course_code,
                "course_name": course_name,
                "type": course_type,
                "attended": attended,
                "total": total,
                "percentage": percentage,
                "status": "Safe" if percentage >= 75.0 else "Shortage",
                "classes_needed": margin["classes_needed"],
                "can_skip": margin["can_skip"],
                "date_logs": [],
            })

    if modal_jobs:
        with ThreadPoolExecutor(max_workers=4) as pool:
            future_to_idx = {
                pool.submit(_fetch_modal, session, path): idx
                for idx, path in modal_jobs
            }
            for fut in as_completed(future_to_idx):
                idx = future_to_idx[fut]
                all_courses[idx]["date_logs"] = fut.result()

    print(f"[fetch] {len(all_courses)} courses for {username} in {(time.perf_counter()-t0)*1000:.0f}ms", flush=True)
    return all_courses