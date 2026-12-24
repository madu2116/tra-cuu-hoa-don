"""
CAPTCHA solver sử dụng ddddocr (local, không cần API key).

- solve_captcha_from_bytes(): ảnh PNG (captcha đăng nhập — login.py chụp màn hình).
- SvgCaptchaReader: captcha SVG của /api/captcha (bắt buộc khi tìm kiếm hóa đơn
  máy tính tiền từ 10/2026 — xem CLAUDE.md 2026-10-27).
"""

import re
from collections import Counter

import ddddocr
from config import BROWSER_CHANNEL, CAPTCHA_MAX_RETRY

_ocr = ddddocr.DdddOcr(show_ad=False)
_ocr_beta = None   # model beta (~nặng hơn) — chỉ nạp khi cần giải captcha SVG

# Captcha GDT: luôn 6 ký tự, chữ HOA + số (đã kiểm tra 9 mẫu thật 2026-10-27)
CAPTCHA_LEN = 6
_VALID_RE   = re.compile(rf"^[A-Z0-9]{{{CAPTCHA_LEN}}}$")


def solve_captcha_from_bytes(image_bytes: bytes) -> str:
    """Nhận bytes ảnh CAPTCHA → trả về chuỗi ký tự giải được."""
    for attempt in range(1, CAPTCHA_MAX_RETRY + 1):
        try:
            result = _ocr.classification(image_bytes).strip().upper()
            if result:
                print(f"[CAPTCHA] Lần {attempt}: '{result}'")
                return result
            print(f"[CAPTCHA] Lần {attempt}: ddddocr trả về rỗng, thử lại...")
        except Exception as e:
            print(f"[CAPTCHA] Lần {attempt}: Lỗi - {e}")

    raise RuntimeError(f"Không giải được CAPTCHA sau {CAPTCHA_MAX_RETRY} lần thử.")


def solve_captcha_from_file(image_path: str) -> str:
    """Đọc từ file ảnh → giải CAPTCHA."""
    with open(image_path, "rb") as f:
        return solve_captcha_from_bytes(f.read())


def vote_captcha(candidates: list[str]) -> str | None:
    """Chọn kết quả đa số trong các bản đọc HỢP LỆ (đúng 6 ký tự A-Z0-9).

    Hoà phiếu → bản xuất hiện trước trong candidates thắng (Counter giữ thứ tự
    chèn) → caller xếp cách đáng tin nhất lên đầu. Không có bản nào hợp lệ →
    None (không gửi đoán bừa lên GDT, lấy captcha khác).
    """
    valid = [c.strip().upper() for c in candidates]
    valid = [c for c in valid if _VALID_RE.match(c)]
    if not valid:
        return None
    return Counter(valid).most_common(1)[0][0]


_FILL_PATH_RE = re.compile(r'<path fill="[^"]+" d="[^"]+"/>')
_COORD_RE     = re.compile(r"([\d.]+) ([\d.]+)")


def split_char_paths(svg: str) -> list[str]:
    """Path ký tự của captcha GDT, trái → phải.

    SVG GDT (thư viện svg-captcha) = 6 `<path fill=…>` (mỗi path đúng 1 ký tự)
    + 2 `<path stroke=… fill="none">` (đường nhiễu cắt ngang). Lấy riêng path có
    fill = bỏ hẳn nhiễu và tách sẵn từng ký tự, sắp theo x nhỏ nhất của path.
    """
    paths = _FILL_PATH_RE.findall(svg)
    return sorted(paths, key=lambda p: min(float(x) for x, _ in _COORD_RE.findall(p)))


def _char_viewbox(path: str, pad: float = 3) -> tuple[float, float, float, float]:
    xs = [float(x) for x, _ in _COORD_RE.findall(path)]
    return min(xs) - pad, 0, max(xs) - min(xs) + 2 * pad, 40


class SvgCaptchaReader:
    """Render SVG → PNG bằng Chromium (Playwright, có sẵn trong bản portable —
    Pillow không đọc được SVG, không thêm dependency native) rồi OCR.

    Benchmark 300 captcha thật (2026-10-27, người kiểm 113 ca khó + mẫu ngẫu
    nhiên — `output/captcha_bench/`): OCR cả ảnh còn nhiễu 82,7%; bỏ nhiễu đọc
    cả chuỗi 97–98%; bỏ nhiễu đọc TỪNG KÝ TỰ 100% (model thường) / 99,7% (beta).
    → bỏ phiếu 4 cách bỏ-nhiễu, cách đọc từng ký tự xếp trước khi hoà phiếu.
    SVG không đúng 6 path ký tự (GDT đổi định dạng) → quay về OCR cả ảnh.

    Browser chỉ mở khi cần lần đầu, tái dùng cho mọi captcha trong 1 lần tìm
    kiếm; gọi close() khi xong.
    """

    def __init__(self):
        self._pw = None
        self._browser = None
        self._page = None

    async def _render(self, inner: str, viewbox=(0, 0, 200, 40)) -> bytes:
        """Render nội dung SVG trong viewBox cho trước, scale 2 (ảnh 2x rõ hơn cho OCR)."""
        if self._browser is None:
            from playwright.async_api import async_playwright
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(headless=True, channel=BROWSER_CHANNEL)
            self._page = await self._browser.new_page(device_scale_factor=2)
        x, y, w, h = viewbox
        await self._page.set_content(
            f'<body style="margin:0;background:#fff"><svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{w}" height="{h}" viewBox="{x},{y},{w},{h}">{inner}</svg></body>')
        return await self._page.locator("svg").first.screenshot()

    async def read(self, svg: str) -> str | None:
        global _ocr_beta
        if _ocr_beta is None:
            _ocr_beta = ddddocr.DdddOcr(show_ad=False, beta=True)

        chars = split_char_paths(svg)
        if len(chars) == CAPTCHA_LEN:
            per_std = per_beta = ""
            for path in chars:
                png = await self._render(path, _char_viewbox(path))
                per_std  += (_ocr.classification(png).strip().upper() or "?")[:1]
                per_beta += (_ocr_beta.classification(png).strip().upper() or "?")[:1]
            clean = await self._render("".join(chars))
            candidates = [per_std, per_beta, _ocr_beta.classification(clean), _ocr.classification(clean)]
        else:
            print(f"[CAPTCHA] ⚠ SVG có {len(chars)} path ký tự (kỳ vọng {CAPTCHA_LEN}) — OCR cả ảnh.")
            inner = svg[svg.index(">") + 1: svg.rindex("</svg>")]
            png = await self._render(inner)
            candidates = [_ocr.classification(png), _ocr_beta.classification(png)]

        result = vote_captcha(candidates)
        print(f"[CAPTCHA] OCR: {[c.upper() for c in candidates]} → {result or 'không chắc'}")
        return result

    async def close(self):
        browser, pw = self._browser, self._pw
        self._browser = self._pw = self._page = None
        if browser is not None:
            await browser.close()
        if pw is not None:
            await pw.stop()
