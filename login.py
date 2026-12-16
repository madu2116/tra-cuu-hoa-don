"""
Module xử lý toàn bộ flow đăng nhập hoadondientu.gdt.gov.vn.

Flow:
  1. Đóng modal thông báo (nếu có)
  2. Click "Đăng nhập" trên nav → mở modal login
  3. Điền user/pass + captcha → submit

Toàn bộ thao tác cố tình mô phỏng người thật (gõ từng ký tự có độ trễ
ngẫu nhiên, di chuyển chuột trước khi click, nghỉ ngẫu nhiên giữa các
bước) — xem CLAUDE.md mục 2026-09-24 "fix 403 hành vi không hợp lệ":
điền form/giải captcha tức thời bị WAF của GDT coi là bot và gắn cờ
NGAY TỪ LÚC LOGIN, khiến mọi request sau đó (kể cả gọi đúng từ browser
thật, đúng session) đều bị 403 dù header/token hoàn toàn hợp lệ.
"""

import asyncio
import random
from playwright.async_api import Page
from captcha import solve_captcha_from_bytes
from config import CAPTCHA_MAX_RETRY


async def _human_pause(a: float, b: float):
    """Nghỉ ngẫu nhiên a-b giây, mô phỏng thời gian phản ứng của người."""
    await asyncio.sleep(random.uniform(a, b))


async def _human_move_and_click(page: Page, selector: str):
    """Di chuyển chuột theo nhiều bước tới phần tử rồi mới click, thay vì
    click tức thời (Playwright mặc định "dịch chuyển" chuột trong 1 bước)."""
    locator = page.locator(selector).first
    box = await locator.bounding_box()
    if box:
        target_x = box["x"] + box["width"] * random.uniform(0.3, 0.7)
        target_y = box["y"] + box["height"] * random.uniform(0.3, 0.7)
        await page.mouse.move(target_x, target_y, steps=random.randint(15, 30))
        await _human_pause(0.05, 0.2)
    await locator.click()


async def _human_type(page: Page, selector: str, text: str):
    """Gõ từng ký tự với độ trễ ngẫu nhiên, thay vì set giá trị tức thời."""
    locator = page.locator(selector).first
    await locator.click()
    await _human_pause(0.1, 0.3)
    await locator.press_sequentially(text, delay=random.randint(60, 180))


# ---------------------------------------------------------------------------
# Selectors (dựa trên DevTools thực tế)
# ---------------------------------------------------------------------------

# Modal thông báo khi mở trang
SEL_MODAL_CLOSE     = "button.ant-modal-close"

# Nút Đăng nhập trên thanh nav
SEL_NAV_LOGIN       = ".home-header-menu-item span:has-text('Đăng nhập')"

# Form đăng nhập (bên trong modal login)
SEL_LOGIN_MODAL     = ".ant-modal-content"
SEL_USERNAME_INPUT  = ".ant-modal-content input[type='text']:first-of-type"
SEL_PASSWORD_INPUT  = ".ant-modal-content input[type='password']"
SEL_CAPTCHA_IMAGE   = ".ant-modal-content img[alt='captcha']"
SEL_CAPTCHA_REFRESH = ".ant-modal-content button.ant-btn-icon-only"
SEL_CAPTCHA_INPUT   = ".ant-modal-content input#cvalue"
SEL_SUBMIT_BUTTON   = ".ant-modal-content button:has-text('Đăng nhập')"

# Kiểm tra login thành công: avatar/tên user xuất hiện trên nav
SEL_POST_LOGIN      = "i.anticon-user"

# ---------------------------------------------------------------------------


async def _close_announcement_modal(page: Page):
    """Đóng modal thông báo (nếu có) khi mới mở trang."""
    try:
        close_btn = page.locator(SEL_MODAL_CLOSE)
        await close_btn.wait_for(state="visible", timeout=5000)
        await close_btn.click()
        print("[Login] Đã đóng modal thông báo.")
    except Exception:
        pass  # Không có modal, bỏ qua


def _accept_all_dialogs(page: Page):
    """Tự động accept tất cả confirm/alert dialog."""
    page.on("dialog", lambda dialog: asyncio.ensure_future(dialog.accept()))


async def _click_nav_login(page: Page):
    """Click nút 'Đăng nhập' trên thanh điều hướng để mở modal login."""
    print("[Login] Click 'Đăng nhập' trên nav...")
    await _human_move_and_click(page, SEL_NAV_LOGIN)
    # Chờ modal login xuất hiện
    await page.wait_for_selector(SEL_LOGIN_MODAL, state="visible", timeout=10000)


async def _get_captcha_bytes(page: Page) -> bytes:
    """Screenshot vùng ảnh CAPTCHA → trả về bytes."""
    captcha_el = page.locator(SEL_CAPTCHA_IMAGE)
    await captcha_el.wait_for(state="visible")
    return await captcha_el.screenshot()


async def _reload_captcha(page: Page):
    """Click nút refresh để tải lại CAPTCHA mới."""
    await _human_move_and_click(page, SEL_CAPTCHA_REFRESH)
    await _human_pause(0.6, 1.2)


async def _fill_and_submit(page: Page, username: str, password: str, captcha_code: str):
    """Điền form và submit — gõ từng ô có độ trễ, nghỉ giữa các bước như người thật."""
    await _human_type(page, SEL_USERNAME_INPUT, username)
    await _human_pause(0.2, 0.5)
    await _human_type(page, SEL_PASSWORD_INPUT, password)
    await _human_pause(0.2, 0.5)
    # Thời gian "đọc" captcha trước khi gõ — OCR giải gần như tức thời,
    # nếu gõ ngay sẽ là dấu hiệu bot rõ ràng nhất trong cả luồng.
    await _human_pause(0.8, 1.8)
    await _human_type(page, SEL_CAPTCHA_INPUT, captcha_code)
    await _human_pause(0.3, 0.8)
    await _human_move_and_click(page, SEL_SUBMIT_BUTTON)


async def _is_login_failed(page: Page) -> bool:
    """Kiểm tra xem có thông báo lỗi sau khi submit không."""
    error_texts = [
        "Mã xác nhận không đúng",
        "Sai mật khẩu",
        "Thông tin đăng nhập không hợp lệ",
        "Tên đăng nhập hoặc mật khẩu không đúng",
    ]
    for text in error_texts:
        if await page.locator(f"text={text}").count() > 0:
            return True
    return False


async def login(page: Page, username: str, password: str) -> bool:
    """
    Thực hiện toàn bộ flow đăng nhập.

    Args:
        page: Playwright Page object
        username: Tên đăng nhập
        password: Mật khẩu

    Returns:
        True nếu login thành công, False nếu thất bại.
    """
    _accept_all_dialogs(page)

    # Bước 0: Đóng modal thông báo nếu có
    await _close_announcement_modal(page)
    await _human_pause(0.5, 1.5)

    # Bước 1: Click Đăng nhập → mở modal login
    await _click_nav_login(page)
    await _human_pause(0.4, 1.0)

    # Bước 2: Giải CAPTCHA + Submit (retry nếu sai)
    for attempt in range(1, CAPTCHA_MAX_RETRY + 1):
        print(f"[Login] Lần thử {attempt}/{CAPTCHA_MAX_RETRY}...")

        captcha_bytes = await _get_captcha_bytes(page)
        captcha_code = solve_captcha_from_bytes(captcha_bytes)
        print(f"[Login] CAPTCHA giải được: {captcha_code}")

        await _fill_and_submit(page, username, password, captcha_code)
        await page.wait_for_timeout(2000)

        if await _is_login_failed(page):
            print(f"[Login] Lần {attempt}: Sai thông tin hoặc CAPTCHA, thử lại...")
            await _reload_captcha(page)
            continue

        # Kiểm tra đã login thành công chưa
        try:
            await page.wait_for_selector(SEL_POST_LOGIN, timeout=5000)
            print("[Login] Đăng nhập thành công!")
            return True
        except Exception:
            print(f"[Login] Lần {attempt}: Chưa xác nhận thành công, thử lại...")
            await _reload_captcha(page)

    print("[Login] Đăng nhập thất bại sau tất cả các lần thử.")
    return False
