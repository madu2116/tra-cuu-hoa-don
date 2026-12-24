"""
Tạo PDF từ hóa đơn điện tử qua API export-xml + Playwright.

Flow:
  1. Với mỗi hóa đơn → gọi API /query/invoices/export-xml → nhận file ZIP
  2. Giải nén ZIP → dùng shared assets (viewinvoice-bg.jpg, sign-check.jpg, details.js) cache ở output/assets/
  3. Mở invoice.html bằng Playwright (file://) → chờ render → xuất PDF
     - A4, lề trên/dưới 10mm, lề trái/phải 5mm
  4. Merge mỗi 50 PDF thành 1 file lớn bằng pypdf
  5. Trả về list[bytes]: mỗi phần tử là 1 merged PDF (50 hóa đơn/file)

Shared assets:
  - invoice_assets/ lưu viewinvoice-bg.jpg, sign-check.jpg, details.js (bundled trong source)
  - Lần đầu extract thì lưu vào đây; các lần sau copy từ đây → tiết kiệm I/O
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote
from typing import Optional

import httpx
from playwright.async_api import async_playwright

from pypdf import PdfReader, PdfWriter

from api_search import _is_transient_500, _make_headers, fetch_invoice_detail, report_progress
from config import BROWSER_CHANNEL
from excel_export import _fmt_date

# ---------------------------------------------------------------------------
# Cấu hình
# ---------------------------------------------------------------------------

API_EXPORT_URL     = "https://hoadondientu.gdt.gov.vn/api/query/invoices/export-xml"
API_EXPORT_URL_SCO = "https://hoadondientu.gdt.gov.vn/api/sco-query/invoices/export-xml"

SHARED_ASSETS_DIR = Path(__file__).parent / "invoice_assets"

# Các file dùng chung cho mọi hóa đơn — cache lại để tránh extract lặp
SHARED_FILES = {"viewinvoice-bg.jpg", "sign-check.jpg", "details.js"}

# Số hóa đơn xử lý song song
CONCURRENCY = 3

# Số hóa đơn tối đa trong 1 merged PDF
MERGE_BATCH_SIZE = 50


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ensure_shared_assets_dir():
    SHARED_ASSETS_DIR.mkdir(parents=True, exist_ok=True)


def _extract_zip(zip_bytes: bytes) -> str:
    """
    Giải nén ZIP vào thư mục tạm, dùng shared assets nếu đã có.

    - Các file trong SHARED_FILES: nếu chưa có trong invoice_assets/ → lưu vào đó + copy vào tmp_dir
                                   nếu đã có → copy từ invoice_assets/ vào tmp_dir
    - Các file khác (invoice.html, invoice.xml) → extract thẳng vào tmp_dir

    Returns:
        Đường dẫn tới thư mục tạm (caller chịu trách nhiệm cleanup).
    """
    _ensure_shared_assets_dir()
    tmp_dir = tempfile.mkdtemp(prefix="hoadon_pdf_")

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for member in zf.namelist():
            dest = os.path.join(tmp_dir, member)
            if member in SHARED_FILES:
                shared_path = SHARED_ASSETS_DIR / member
                if not shared_path.exists():
                    # Lưu vào shared assets lần đầu
                    shared_path.write_bytes(zf.read(member))
                # Copy từ shared vào tmp_dir
                shutil.copy2(str(shared_path), dest)
            else:
                # Extract thẳng (invoice.html, invoice.xml, ...)
                with zf.open(member) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)

    return tmp_dir


_JS_INLINE_CACHE: dict[str, str] = {}


def _patch_html_assets(
    html_path: str,
    qrcode_override: Optional[str] = None,
    currency_override: Optional[str] = None,
) -> dict:
    """Patch invoice.html để hiển thị đúng background và QR khi render PDF.

    Fix 1 — Background image:
        Inject một <div> position:fixed z-index:-1 vào đầu <body> với background-image
        trỏ absolute file:// path tới viewinvoice-bg.jpg.
        Lý do: invoice CSS có @media print { background: none } làm mất background gốc.
        Div mới không có rule đó → hiển thị đúng trong PDF mà không cần biết class name.

    Fix 2 — QR code (details.js):
        Thay <script src="details.js"> bằng <script>...nội dung inline...</script>.
        Lý do: với file://, networkidle fire gần như ngay lập tức (không có HTTP request),
        nên 1000ms timeout bắt đầu đếm trước khi details.js load xong → QR render không kịp.
        Inline script execute ngay khi HTML parse → loại bỏ race condition.
        Dùng lambda trong re.sub để tránh crash khi JS chứa ký tự \\ (ví dụ regex \d trong jQuery).

    Fix 3 — QR rỗng do export-xml thiếu data (xem CLAUDE.md, mục 2026-06-25):
        Với một số loại hóa đơn, GDT trả `<input id="qrcodeContent" value="">` rỗng
        trong export-xml, dù JSON `/query/invoices/detail` của CHÍNH hóa đơn đó có field
        `qrcode` đầy đủ. Nếu caller truyền qrcode_override (lấy từ /detail), điền giá trị
        đó vào value="" để plugin jquery.qrcode vẽ đúng — dùng đúng chuỗi GDT cung cấp,
        không tự tạo/đoán QR.

    Fix 4 — Thiếu khối "Đơn vị tiền tệ" (xem CLAUDE.md, mục 2026-06-25):
        export-xml bỏ hẳn khối <li> "Đơn vị tiền tệ" giữa "Hình thức thanh toán"
        và "Số bảng kê", dù web thật (render từ /detail, field `dvtte`) luôn hiển thị.
        Inject thêm 1 <li> cùng cấu trúc ngay sau khối "Hình thức thanh toán".

    Returns:
        dict {"qr_patched": bool, "currency_patched": bool}
    """
    html_dir = Path(html_path).parent

    with open(html_path, "r", encoding="utf-8") as f:
        content = f.read()

    # --- Fix 3: điền qrcodeContent nếu export-xml trả rỗng ---
    qr_patched = False
    if qrcode_override:
        content, n = re.subn(
            r'(<input[^>]*id=["\']qrcodeContent["\'][^>]*value=)["\']{2}',
            lambda m, v=qrcode_override: m.group(1) + '"' + v + '"',
            content,
            count=1,
            flags=re.IGNORECASE,
        )
        qr_patched = n > 0
        if n == 0:
            print("[PDF] ⚠ Không patch được qrcodeContent (không khớp pattern value=\"\")")

    # --- Fix 4: inject khối "Đơn vị tiền tệ" nếu export-xml thiếu ---
    currency_patched = False
    if currency_override and "Đơn vị tiền tệ" not in content:
        currency_li = (
            '<li><div class="data-item"><div class="di-label">'
            '<span>Đơn vị tiền tệ:</span></div><div class="di-value">'
            f'<div>{currency_override}</div></div></div></li>'
        )
        content, n = re.subn(
            r'(<span>H&igrave;nh thức thanh to&aacute;n:</span>.*?</li>)',
            lambda m, li=currency_li: m.group(1) + li,
            content,
            count=1,
            flags=re.IGNORECASE | re.DOTALL,
        )
        currency_patched = n > 0
        if n == 0:
            print("[PDF] ⚠ Không patch được khối Đơn vị tiền tệ (không khớp pattern Hình thức thanh toán)")

    # --- Fix 1: inject background div ---
    bg_path = (html_dir / "viewinvoice-bg.jpg").resolve()
    if not bg_path.exists():
        bg_path = (SHARED_ASSETS_DIR / "viewinvoice-bg.jpg").resolve()
    if bg_path.exists():
        bg_url = bg_path.as_uri()
        bg_div = (
            f'<div style="position:fixed;top:0;left:0;width:100%;height:100%;'
            f'background-image:url(\'{bg_url}\');background-size:cover;'
            f'background-position:center center;'
            f'-webkit-print-color-adjust:exact!important;'
            f'print-color-adjust:exact!important;'
            f'z-index:-1;pointer-events:none;margin:0;padding:0;"></div>'
        )
        content = re.sub(
            r'(<body[^>]*>)',
            lambda m, d=bg_div: m.group(0) + d,
            content,
            count=1,
            flags=re.IGNORECASE,
        )

    # --- Fix 2: inline details.js ---
    js_path = html_dir / "details.js"
    if not js_path.exists():
        js_path = SHARED_ASSETS_DIR / "details.js"
    if js_path.exists():
        if "details.js" not in _JS_INLINE_CACHE:
            _JS_INLINE_CACHE["details.js"] = js_path.read_text(encoding="utf-8", errors="replace")
        inline_tag = f"<script>{_JS_INLINE_CACHE['details.js']}</script>"
        content = re.sub(
            r'<script[^>]+src=["\']\.?/?details\.js["\'][^>]*>\s*</script>',
            lambda _, t=inline_tag: t,
            content,
            flags=re.IGNORECASE,
        )

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(content)

    return {"qr_patched": qr_patched, "currency_patched": currency_patched}


def _export_action(tab: str, invoice_type: str) -> str:
    """Header Action đúng như web GDT gửi khi bấm "Xuất xml" (đọc từ JS bundle
    2026-10-27), encodeURIComponent → ASCII thuần (Playwright/httpx không nhận
    ký tự non-ASCII trong header — lý do bản đầu dùng "ket-xuat-xml")."""
    loai = "máy tính tiền " if invoice_type == "may_tinh_tien" else ""
    chieu = "bán ra" if tab == "ban_ra" else "mua vào"
    return quote(f"Xuất xml (hóa đơn {loai}{chieu})", safe="-_.!~*'()")


async def _fetch_zip(
    client: httpx.AsyncClient, token: str, inv: dict,
    tab: str = "mua_vao", invoice_type: str = "hddt", log_tag: str = "PDF",
) -> tuple[Optional[bytes], Optional[str]]:
    """Gọi API export-xml để lấy file ZIP của hóa đơn. Trả về (zip_bytes, error_reason).

    Retry giống fetch_invoice_detail() (api_search.py) — 429 thử lại tối đa 3
    lần (backoff 5s/10s/15s), lỗi mạng/timeout thoáng qua thử lại tối đa 3 lần
    (2s). Trước đây không có retry nào nên 1 lần GDT trả lỗi giữa hàng trăm
    request là mất luôn 1 hóa đơn khỏi PDF, im lặng (cùng dạng lỗi đã xác nhận
    bên Xuất Excel — xem CLAUDE.md 2026-06-26).

    Gọi bằng httpx + _make_headers() (cùng đường với search/detail), KHÔNG qua
    context.request của Playwright: bản cũ chỉ gửi 4 header, thiếu
    priority/request-id → WAF GDT trả 403 "hành vi không hợp lệ" (xem
    CLAUDE.md 2026-09-24 "tìm ra nguyên nhân thật của 403" + 2026-10-27).
    """
    label = f"{inv.get('khhdon', '?')}/{inv.get('shdon', '?')}"
    headers = {**_make_headers(token, tab), "Action": _export_action(tab, invoice_type)}
    params = {
        "nbmst":    inv["nbmst"],
        "khhdon":   inv["khhdon"],
        "shdon":    inv["shdon"],
        "khmshdon": inv["khmshdon"],
    }
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    base_url = API_EXPORT_URL_SCO if invoice_type == "may_tinh_tien" else API_EXPORT_URL
    url = f"{base_url}?{qs}"

    for attempt in range(1, 4):
        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 429 or _is_transient_500(resp):
                if attempt == 3:
                    reason = f"HTTP {resp.status_code} (đã thử 3 lần): {resp.text[:120]}"
                    print(f"[{log_tag}] ✗ {label} — {reason}")
                    return None, reason
                wait_s = 5 * attempt
                print(f"[{log_tag}] HTTP {resp.status_code} {label} — đợi {wait_s}s rồi thử lại lần {attempt + 1}/3...")
                await asyncio.sleep(wait_s)
                continue
            if resp.status_code == 200:
                data = resp.content
                print(f"[{log_tag}] ✓ ZIP {label} ({len(data) // 1024}KB)")
                return data, None
            reason = f"HTTP {resp.status_code}: {resp.text[:200]}"
            print(f"[{log_tag}] ✗ {label} — {reason}")
            return None, reason
        except Exception as e:
            if attempt == 3:
                reason = f"Lỗi mạng (đã thử {attempt} lần): {e}"
                print(f"[{log_tag}] ✗ {label} — {reason}")
                return None, reason
            print(f"[{log_tag}] Lỗi mạng {label} ({e}) — thử lại lần {attempt + 1}/3...")
            await asyncio.sleep(2)


def _extract_dvtte_from_xml(tmp_dir: str) -> Optional[str]:
    """Lấy <DVTTe> từ invoice.xml (cùng ZIP với invoice.html) — miễn phí, không
    cần gọi /detail. Trả None nếu không có file/field (giữ hành vi cũ: không patch)."""
    xml_path = os.path.join(tmp_dir, "invoice.xml")
    if not os.path.exists(xml_path):
        return None
    try:
        content = Path(xml_path).read_text(encoding="utf-8", errors="replace")
        m = re.search(r"<DVTTe>([^<]*)</DVTTe>", content, re.IGNORECASE)
        return m.group(1).strip() if m and m.group(1).strip() else None
    except Exception:
        return None


def _is_qrcode_content_empty(html_path: str) -> bool:
    """True nếu invoice.html có <input id="qrcodeContent" value=""> rỗng."""
    try:
        content = Path(html_path).read_text(encoding="utf-8", errors="replace")
        return bool(re.search(
            r'<input[^>]*id=["\']qrcodeContent["\'][^>]*value=["\']{2}',
            content, re.IGNORECASE,
        ))
    except Exception:
        return False


# JS: kiểm tra canvas QR (#qrcodeTable canvas, vẽ bằng jquery.qrcode plugin) đã có
# pixel đen thật (không còn trắng/trong suốt toàn bộ) — tín hiệu đáng tin cậy hơn
# việc đoán thời gian, vì plugin vẽ QR bằng fillRect đồng bộ ngay khi script chạy.
_JS_QR_DRAWN = """
() => {
    const canvas = document.querySelector('#qrcodeTable canvas');
    if (!canvas) return false;
    const ctx = canvas.getContext('2d');
    const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    for (let i = 0; i < data.length; i += 4) {
        if (data[i] < 250 || data[i + 1] < 250 || data[i + 2] < 250) return true;
    }
    return false;
}
"""

# JS: tất cả <img> được convert từ <canvas> (đánh dấu class qr-converted-img)
# đã decode xong (complete + có kích thước thật) trước khi gọi page.pdf().
_JS_CONVERTED_IMGS_LOADED = """
() => Array.from(document.querySelectorAll('img.qr-converted-img'))
        .every(img => img.complete && img.naturalWidth > 0)
"""


async def _html_to_pdf_bytes(context, html_dir: str, label: str = "") -> tuple[bytes, Optional[str]]:
    """
    Mở invoice.html bằng Playwright và xuất PDF.

    Margins: top/bottom 10mm, left/right 5mm, A4, in background.
    Returns (pdf_bytes, warning) — warning is None nếu mọi điều kiện chờ đều
    thỏa mãn đúng hạn, hoặc chuỗi mô tả rủi ro (ví dụ QR có thể chưa vẽ xong).
    """
    prefix = f"[PDF] {label}" if label else "[PDF]"
    html_file = os.path.join(html_dir, "invoice.html")
    page = await context.new_page()
    warning: Optional[str] = None
    try:
        print(f"{prefix} → đang tải trang invoice...")
        await page.goto(Path(html_file).as_uri())
        try:
            await page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)

        print(f"{prefix} → chờ QR vẽ xong (poll, tối đa 8s)...")
        try:
            await page.wait_for_function(_JS_QR_DRAWN, timeout=8000)
        except Exception:
            warning = "QR có thể chưa vẽ xong (timeout 8s khi kiểm tra canvas)"
            print(f"{prefix} ⚠ {warning} — vẫn tiếp tục.")
            # Chẩn đoán: in ra giá trị qrcodeContent thật + có canvas/script hay không,
            # để biết do thiếu dữ liệu QR hay do script chưa kịp chạy.
            try:
                debug_info = await page.evaluate("""
                    () => ({
                        qrcodeContent: document.querySelector('#qrcodeContent')?.value ?? '<<KHÔNG TÌM THẤY #qrcodeContent>>',
                        hasCanvas: !!document.querySelector('#qrcodeTable canvas'),
                        qrcodeTableHTML: document.querySelector('#qrcodeTable')?.outerHTML?.slice(0, 300) ?? '<<KHÔNG TÌM THẤY #qrcodeTable>>',
                    })
                """)
                print(f"{prefix} [DEBUG QR] qrcodeContent={debug_info['qrcodeContent']!r} "
                      f"hasCanvas={debug_info['hasCanvas']} "
                      f"qrcodeTableHTML={debug_info['qrcodeTableHTML']!r}")
            except Exception as dbg_e:
                print(f"{prefix} [DEBUG QR] Lỗi khi lấy debug info: {dbg_e}")

        # Convert canvas → img để PDF renderer capture đúng.
        # QR plugin dùng fillRect thuần JS (không cross-origin) → canvas không bị tainted
        # → toDataURL() hoạt động. <img data-uri> luôn được Chromium PDF capture đúng,
        # khác với <canvas> đôi khi bị bỏ qua do GPU compositing pipeline chưa xong.
        print(f"{prefix} → chuyển canvas → ảnh tĩnh...")
        await page.evaluate("""
            document.querySelectorAll('canvas').forEach(function(canvas) {
                var img = document.createElement('img');
                img.className = 'qr-converted-img';
                img.src = canvas.toDataURL('image/png');
                img.width = canvas.width;
                img.height = canvas.height;
                img.style.cssText = canvas.style.cssText;
                canvas.parentNode.replaceChild(img, canvas);
            });
        """)

        # Chờ Chromium decode + paint xong các <img> mới thay cho canvas
        # (page.evaluate() return ngay khi replaceChild xong, nhưng decode ảnh
        # base64 + layout/paint/composite chạy bất đồng bộ).
        print(f"{prefix} → chờ ảnh QR decode xong (poll, tối đa 5s)...")
        try:
            await page.wait_for_function(_JS_CONVERTED_IMGS_LOADED, timeout=5000)
        except Exception:
            warning = warning or "Ảnh QR có thể chưa decode xong (timeout 5s)"
            print(f"{prefix} ⚠ {warning} — vẫn tiếp tục.")

        # Ép Chromium in background image khi render PDF
        await page.add_style_tag(content=(
            "* { -webkit-print-color-adjust: exact !important;"
            " print-color-adjust: exact !important; }"
        ))

        print(f"{prefix} → đang xuất PDF...")
        pdf_bytes = await page.pdf(
            format="A4",
            print_background=True,
            margin={
                "top":    "10mm",
                "bottom": "10mm",
                "left":   "5mm",
                "right":  "5mm",
            },
        )
        return pdf_bytes, warning
    finally:
        await page.close()


async def _process_one(
    sem: asyncio.Semaphore,
    context,
    token: str,
    inv: dict,
    http_client: httpx.AsyncClient,
    tab: str,
    invoice_type: str = "hddt",
) -> dict:
    """
    Xử lý 1 hóa đơn: download ZIP → extract → PDF bytes → cleanup.

    Returns:
        dict {"label": str, "ok": bool, "pdf": bytes|None, "error": str|None,
              "warning": str|None}  — warning: rủi ro không gây fail (ví dụ QR
              có thể chưa vẽ xong), vẫn nên hiển thị để người dùng tự kiểm tra lại.
    """
    label = f"{inv.get('khhdon', '?')}/{inv.get('shdon', '?')}"
    async with sem:
        zip_bytes, error = await _fetch_zip(http_client, token, inv, tab, invoice_type)
        if not zip_bytes:
            return {"label": label, "ok": False, "pdf": None, "error": error, "warning": None}

        tmp_dir = None
        try:
            tmp_dir = _extract_zip(zip_bytes)
            html_path = os.path.join(tmp_dir, "invoice.html")
            if not os.path.exists(html_path):
                error = "Không tìm thấy invoice.html trong ZIP"
                print(f"[PDF] ✗ {label} — {error}")
                return {"label": label, "ok": False, "pdf": None, "error": error, "warning": None}

            # Đơn vị tiền tệ: lấy thẳng từ invoice.xml (cùng ZIP, miễn phí — đã xác
            # nhận field <DVTTe> luôn có trong XML, không cần gọi /detail riêng).
            currency_override = _extract_dvtte_from_xml(tmp_dir)

            # QR: chỉ gọi /detail khi export-xml THẬT SỰ thiếu (qrcodeContent rỗng) —
            # field "qrcode" không tồn tại trong invoice.xml nên không có cách nào lấy
            # miễn phí, nhưng đa số hóa đơn không bị thiếu nên tránh gọi tràn lan.
            qrcode_override = None
            if _is_qrcode_content_empty(html_path):
                try:
                    detail = await fetch_invoice_detail(token, inv, http_client, tab, invoice_type)
                    if detail and detail.get("qrcode"):
                        qrcode_override = detail["qrcode"]
                except Exception as e:
                    print(f"[PDF] {label} ⚠ Không lấy được /detail để fallback QR: {e}")

            patched = _patch_html_assets(html_path, qrcode_override, currency_override)
            notes = []
            if patched["qr_patched"]:
                notes.append("QR")
            if patched["currency_patched"]:
                notes.append("Đơn vị tiền tệ")
            if notes:
                print(f"[PDF] {label} → export-xml thiếu {', '.join(notes)}, đã tự bổ sung từ /detail.")

            pdf_bytes, warning = await _html_to_pdf_bytes(context, tmp_dir, label)
            if warning:
                print(f"[PDF] ⚠ {label} — {warning}")
            elif notes:
                print(f"[PDF] ✓ {label} ({', '.join(notes)} đã được bổ sung tự động)")
            else:
                print(f"[PDF] ✓ {label}")
            return {"label": label, "ok": True, "pdf": pdf_bytes, "error": None, "warning": warning}

        except Exception as e:
            error = f"Lỗi xử lý: {e}"
            print(f"[PDF] ✗ {label} — {error}")
            return {"label": label, "ok": False, "pdf": None, "error": error, "warning": None}
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)


def _merge_pdfs(pdf_bytes_list: list[bytes]) -> bytes:
    """Merge danh sách PDF bytes thành 1 PDF dùng pypdf."""
    writer = PdfWriter()
    for pdf_bytes in pdf_bytes_list:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        for page in reader.pages:
            writer.add_page(page)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def generate_and_merge_pdfs(
    token: str,
    cookies: dict,
    invoices: list[dict],
    tab: str = "mua_vao",
    invoice_type: str = "hddt",
    missing: Optional[list[str]] = None,
) -> list[bytes]:
    """
    Tạo PDF cho từng hóa đơn, sau đó merge mỗi 50 cái thành 1 file.

    Args:
        token:        JWT Bearer token.
        cookies:      Dict cookies từ login (name → value).
        invoices:     Danh sách dict, mỗi dict cần có: nbmst, khhdon, shdon, khmshdon.
        tab:          "ban_ra" hoặc "mua_vao" — dùng khi gọi /detail để fallback QR.
        invoice_type: "hddt" hoặc "may_tinh_tien" — xác định endpoint detail đúng.
        missing:      list rỗng của caller — được điền "ký hiệu/số" của các hóa
                      đơn không tạo được PDF.

    Returns:
        List[bytes]: mỗi phần tử là 1 merged PDF (tối đa MERGE_BATCH_SIZE hóa đơn/file).
        Trả về list rỗng nếu không có hóa đơn nào thành công.
    """
    if not invoices:
        return []

    print(f"[PDF] Bắt đầu tạo PDF cho {len(invoices)} hóa đơn (concurrency={CONCURRENCY})...")

    async with async_playwright() as p, httpx.AsyncClient(timeout=30, cookies=cookies) as http_client:
        browser = await p.chromium.launch(
            headless=True,
            args=["--allow-file-access-from-files"],
            channel=BROWSER_CHANNEL,
        )
        # Browser chỉ dùng để render invoice.html (file://) → PDF; mọi request
        # tới GDT đi qua http_client (cookies + _make_headers) — xem _fetch_zip.
        context = await browser.new_context()

        sem = asyncio.Semaphore(CONCURRENCY)
        done = 0

        async def _one_with_progress(inv):
            nonlocal done
            try:
                return await _process_one(sem, context, token, inv, http_client, tab, invoice_type)
            finally:
                done += 1
                report_progress(done, len(invoices))

        tasks = [_one_with_progress(inv) for inv in invoices]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        await browser.close()

    # Tách kết quả thành công/lỗi, giữ nguyên thứ tự để dễ đối chiếu
    successful: list[bytes] = []
    failed: list[tuple[str, str]] = []
    for inv, r in zip(invoices, results):
        if isinstance(r, Exception):
            label = f"{inv.get('khhdon', '?')}/{inv.get('shdon', '?')}"
            failed.append((label, f"Exception không xử lý: {r}"))
            continue
        if r["ok"]:
            successful.append(r["pdf"])
        else:
            failed.append((r["label"], r["error"] or "Không rõ nguyên nhân"))

    if missing is not None:
        missing.extend(label for label, _ in failed)

    print(f"\n[PDF] ===== KẾT QUẢ CHI TIẾT ({len(successful)}/{len(invoices)} thành công) =====")
    for inv, r in zip(invoices, results):
        if isinstance(r, Exception):
            label = f"{inv.get('khhdon', '?')}/{inv.get('shdon', '?')}"
            print(f"[PDF]   ✗ {label} — Exception không xử lý: {r}")
        elif r["ok"] and r.get("warning"):
            print(f"[PDF]   ⚠ {r['label']} — {r['warning']} (kiểm tra lại QR trong file)")
        elif r["ok"]:
            print(f"[PDF]   ✓ {r['label']}")
        else:
            print(f"[PDF]   ✗ {r['label']} — {r['error']}")
    print("[PDF] " + "=" * 50)

    if not successful:
        print("[PDF] Không có PDF nào được tạo thành công.")
        return []

    # Merge theo batch MERGE_BATCH_SIZE
    merged: list[bytes] = []
    for i in range(0, len(successful), MERGE_BATCH_SIZE):
        batch = successful[i: i + MERGE_BATCH_SIZE]
        print(f"[PDF] Merge batch {i // MERGE_BATCH_SIZE + 1}: {len(batch)} PDF...")
        merged.append(_merge_pdfs(batch))

    print(f"[PDF] Hoàn tất: {len(merged)} file PDF merged.")
    return merged


# ---------------------------------------------------------------------------
# Tải XML hàng loạt
# ---------------------------------------------------------------------------
# Nằm trong module này (không tách file mới) vì updater.py của bản portable đã
# cài chỉ đồng bộ đúng danh sách file cố định.

_UNSAFE_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def invoice_file_stem(inv: dict) -> str:
    """"2026-12-03_0100000000_1C26TAA_15.xml" — ngày lập (giờ VN), MST người bán,
    mẫu số + ký hiệu, số hóa đơn. Sắp theo tên là theo ngày."""
    day = _fmt_date(inv.get("tdlap"))                       # dd/MM/yyyy
    parts = day.split("/")
    day = "-".join(reversed(parts)) if len(parts) == 3 else ""
    series = f"{inv.get('khmshdon') or ''}{inv.get('khhdon') or ''}"
    name = "_".join(str(p) for p in (day, inv.get("nbmst"), series, inv.get("shdon")) if p)
    return _UNSAFE_NAME_CHARS.sub("-", name)


def _xml_from_zip(zip_bytes: bytes) -> Optional[bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            return zf.read("invoice.xml")
    except (zipfile.BadZipFile, KeyError):
        return None


async def generate_xml_zip(
    token: str,
    cookies: dict,
    invoices: list[dict],
    tab: str = "mua_vao",
    invoice_type: str = "hddt",
) -> tuple[Optional[bytes], int, list[str]]:
    """Gọi export-xml TUẦN TỰ từng hóa đơn, gom invoice.xml (giữ nguyên byte, để
    không làm hỏng chữ ký số) vào 1 ZIP.

    Returns:
        (zip_bytes | None nếu không lấy được cái nào, số file XML, danh sách
        "ký hiệu/số" bị thiếu — cũng được ghi vào _hoa_don_thieu.txt trong ZIP).
    """
    buf = io.BytesIO()
    failed: list[str] = []
    used: set[str] = set()
    total = len(invoices)

    async with httpx.AsyncClient(timeout=30, cookies=cookies) as client:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
            for i, inv in enumerate(invoices, 1):
                label = f"{inv.get('khhdon', '?')}/{inv.get('shdon', '?')}"
                zip_bytes, error = await _fetch_zip(client, token, inv, tab, invoice_type, log_tag="XML")
                if error and error.startswith("HTTP 401"):
                    raise RuntimeError("Token hết hạn hoặc không hợp lệ (401 Unauthorized)")
                xml = _xml_from_zip(zip_bytes) if zip_bytes else None
                if xml is None:
                    failed.append(label)
                    print(f"[XML] ({i}/{total}) ✗ {label} — không lấy được XML")
                else:
                    stem, n = invoice_file_stem(inv), 2
                    name = f"{stem}.xml"
                    while name in used:
                        name, n = f"{stem}_{n}.xml", n + 1
                    used.add(name)
                    out.writestr(name, xml)
                    print(f"[XML] ({i}/{total}) ✓ {label}")
                report_progress(i, total)
                if i < total:
                    await asyncio.sleep(0.3)
            if failed and used:
                out.writestr("_hoa_don_thieu.txt",
                             "Các hóa đơn KHÔNG tải được XML (ký hiệu/số):\r\n" + "\r\n".join(failed) + "\r\n")

    print(f"[XML] Hoàn tất: {len(used)}/{total} file XML.")
    return (buf.getvalue() if used else None), len(used), failed
