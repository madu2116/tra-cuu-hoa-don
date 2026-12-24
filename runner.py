"""
Core automation runner.
- run_login()  : Playwright login → trả JWT token
- run_search() : Tìm kiếm hóa đơn qua API (dùng JWT từ run_login)
"""

from playwright.async_api import async_playwright
from playwright_stealth import Stealth

from config import LOGIN_URL, HEADLESS, SLOW_MO, BROWSER_CHANNEL
from login import login
from api_search import search_invoices_api


# ── Login ──────────────────────────────────────────────────────────────────

async def run_login(username: str, password: str) -> tuple[str, dict]:
    """
    Chạy Playwright để đăng nhập và bắt JWT token + session cookies.
    Trả về (token, cookies_dict). Raise RuntimeError nếu thất bại.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=HEADLESS, slow_mo=SLOW_MO, channel=BROWSER_CHANNEL)
        context = await browser.new_context()
        # Vá nhiều dấu hiệu CDP/automation (navigator.webdriver, chrome.runtime,
        # plugins, webgl vendor...) — patch thủ công 1 thuộc tính không đủ, WAF
        # GDT vẫn gắn cờ session lúc login (xem CLAUDE.md 2026-09-24).
        await Stealth().apply_stealth_async(context)
        page    = await context.new_page()

        token: str | None = None

        def _capture(request):
            nonlocal token
            if token:
                return
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                token = auth[7:]
                print(f"[Login] JWT token bắt được ({len(token)} chars)")

        page.on("request", _capture)

        print(f"[Login] Mở trang: {LOGIN_URL}")
        resp = await page.goto(LOGIN_URL, timeout=60000, wait_until="domcontentloaded")

        if resp and resp.status == 403:
            await browser.close()
            raise RuntimeError(
                "GDT đang chặn truy cập (403 Forbidden) — có thể do đăng nhập "
                "nhiều tài khoản khác nhau liên tục trong thời gian ngắn. "
                "Vui lòng dừng vài giờ rồi thử lại với 1 tài khoản."
            )
        if resp and resp.status >= 400:
            await browser.close()
            raise RuntimeError(
                f"Không mở được trang đăng nhập GDT (HTTP {resp.status}). "
                "Server có thể đang bảo trì hoặc tạm chặn — vui lòng thử lại sau."
            )

        ok = await login(page, username, password)
        if not ok:
            await browser.close()
            raise RuntimeError("Đăng nhập thất bại — sai thông tin hoặc CAPTCHA")

        # Đảm bảo đã bắt được token (trigger thêm nếu chưa)
        if not token:
            print("[Login] Chờ token từ request...")
            await page.wait_for_timeout(3000)

        # Lấy cookies trước khi đóng browser
        all_cookies = await context.cookies()
        cookies = {c["name"]: c["value"] for c in all_cookies}
        print(f"[Login] Đã lấy {len(cookies)} cookies từ session")

        await browser.close()

        if not token:
            raise RuntimeError("Đăng nhập thành công nhưng không bắt được JWT token")

        return token, cookies


# ── Search ─────────────────────────────────────────────────────────────────

async def run_search(params: dict, ask_captcha=None, **stream) -> tuple[list[dict], int]:
    """
    Tìm kiếm hóa đơn qua API trực tiếp dùng JWT token.
    params: dict từ web UI (token, tab, các điều kiện lọc).
    ask_captcha: hỏi người dùng captcha khi OCR không giải được (HĐ máy tính tiền).
    """
    token = params.get("token", "")
    if not token:
        raise RuntimeError("Thiếu token — vui lòng đăng nhập trước")

    results, total = await search_invoices_api(token, params, ask_captcha, **stream)
    return results, total
