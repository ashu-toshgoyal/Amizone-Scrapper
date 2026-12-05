import os
import json
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

load_dotenv()


def refresh_cookies(username: str = None, password: str = None):
    user = username or os.getenv("AMIZONE_USER")
    pwd = password or os.getenv("AMIZONE_PASS")

    if not user or not pwd:
        raise ValueError("Amizone username and password are required.")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir="./chrome_profile",
            channel="chrome",
            headless=False,
            args=["--disable-blink-features=AutomationControlled"]
        )
        page = context.pages[0]
        page.goto("https://s.amizone.net/", wait_until="domcontentloaded")

        if "Home" not in page.url:
            # 1. Fill visible username & password
            user_input = page.locator('input[name="UserName"]:visible, input[placeholder*="User Name"]:visible').first
            pass_input = page.locator('input[name="Password"]:visible, input[placeholder*="Password"]:visible').first

            user_input.wait_for(state="visible", timeout=15000)
            user_input.fill(user)
            pass_input.fill(pwd)

            # 2. Wait for Cloudflare Turnstile token to actually be generated (up to 30s)
            try:
                page.wait_for_function(
                    """() => {
                        const tokenInput = document.querySelector('input[name="cf-turnstile-response"]');
                        return tokenInput && tokenInput.value && tokenInput.value.length > 0;
                    }""",
                    timeout=30000
                )
            except Exception:
                # Fallback brief wait if Turnstile widget isn't present on the page
                page.wait_for_timeout(4000)

            # 3. Now click LOGIN once the green checkmark is ready
            submit_btn = page.locator('button:has-text("LOGIN"):visible, input[type="submit"]:visible').first
            submit_btn.click()
            page.wait_for_url("**/Home**", timeout=60000)

        cookies = context.cookies()
        ua = page.evaluate("navigator.userAgent")
        with open("session_cookies.json", "w") as f:
            json.dump({"user_id": user, "user_agent": ua, "cookies": cookies}, f, indent=2)

        print("Session cookies saved to session_cookies.json")
        context.close()


if __name__ == "__main__":
    refresh_cookies()