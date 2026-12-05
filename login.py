import os
import json
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

load_dotenv()


def refresh_cookies(username: str = None, password: str = None):
    user = (username or os.getenv("AMIZONE_USER") or "").strip()
    pwd = (password or os.getenv("AMIZONE_PASS") or "").strip()

    if not user or not pwd:
        raise ValueError("Amizone username and password are required.")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="chrome",
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context()
        try:
            page = context.new_page()
            page.goto("https://s.amizone.net/", wait_until="domcontentloaded", timeout=30000)

            if "Home" not in page.url:
                user_input = page.locator(
                    'input[name="UserName"]:visible, input[placeholder*="User Name"]:visible'
                ).first
                pass_input = page.locator(
                    'input[name="Password"]:visible, input[placeholder*="Password"]:visible'
                ).first

                user_input.wait_for(state="visible", timeout=15000)
                user_input.fill(user)
                pass_input.fill(pwd)

                try:
                    page.wait_for_function(
                        """() => {
                            const tokenInput = document.querySelector('input[name="cf-turnstile-response"]');
                            return tokenInput && tokenInput.value && tokenInput.value.length > 0;
                        }""",
                        timeout=30000,
                    )
                except Exception:
                    page.wait_for_timeout(4000)

                submit_btn = page.locator(
                    'button:has-text("LOGIN"):visible, input[type="submit"]:visible'
                ).first
                submit_btn.click()
                page.wait_for_url("**/Home**", timeout=60000)

            cookies = context.cookies()
            ua = page.evaluate("navigator.userAgent")
            with open("session_cookies.json", "w") as f:
                json.dump({"user_id": user, "user_agent": ua, "cookies": cookies}, f, indent=2)

            print("Session cookies saved to session_cookies.json")
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    refresh_cookies()