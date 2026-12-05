import os
import json
import re
import math
import time
from datetime import datetime
import requests
from bs4 import BeautifulSoup
from login import refresh_cookies


def calculate_margin(attended: int, total: int, target: float = 75.0) -> dict:
    """Calculates classes needed to reach 75% or classes you can skip safely."""
    if total == 0:
        return {"classes_needed": 0, "can_skip": 0}
    current_pct = (attended / total) * 100
    if current_pct < target:
        return {"classes_needed": max(0, math.ceil((0.75 * total - attended) / 0.25)), "can_skip": 0}
    return {"classes_needed": 0, "can_skip": max(0, math.floor((attended / 0.75) - total))}


def get_session(username: str = None, password: str = None, force_login: bool = False) -> requests.Session:
    need_refresh = force_login or not os.path.exists("session_cookies.json")

    if not need_refresh and username:
        with open("session_cookies.json", "r") as f:
            saved = json.load(f)
        if saved.get("user_id") != username:
            need_refresh = True

    if need_refresh:
        refresh_cookies(username, password)

    with open("session_cookies.json", "r") as f:
        data = json.load(f)

    s = requests.Session()
    s.headers.update({
        "User-Agent": data["user_agent"],
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://s.amizone.net/Home",
    })
    for c in data["cookies"]:
        s.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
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


def fetch_all_attendance(
    include_date_logs: bool = True,
    username: str = None,
    password: str = None,
    force_login: bool = False
) -> list:
    start_time = time.perf_counter()
    session = get_session(username, password, force_login)

    res = session.get("https://s.amizone.net/Academics/MyCourses")
    if "UserName" in res.text or res.status_code != 200:
        print("Session expired—refreshing cookies...")
        refresh_cookies(username, password)
        session = get_session(username, password, force_login=False)
        res = session.get("https://s.amizone.net/Academics/MyCourses")

    soup = BeautifulSoup(res.text, "html.parser")
    all_courses = []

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

            date_logs = []
            if include_date_logs and match:
                btn = row.find_all("td")[-1].find(["a", "button"])
                if btn:
                    href = btn.get("href", "")
                    onclick = btn.get("onclick", "")
                    url_match = re.search(r"(/Academics/[^'\"\s)]+)", href + " " + onclick)
                    if url_match:
                        modal_res = session.get("https://s.amizone.net" + url_match.group(1))
                        date_logs = parse_modal_html(modal_res.text)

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
                "date_logs": date_logs,
            })

    with open("attendance_output.json", "w") as f:
        json.dump(all_courses, f, indent=2)

    elapsed = time.perf_counter() - start_time
    print(f"Done! Extracted {len(all_courses)} courses in {elapsed:.2f} seconds.")
    return all_courses


if __name__ == "__main__":
    fetch_all_attendance(include_date_logs=True)