"""
Gọi API tìm kiếm hóa đơn trực tiếp (không qua Playwright).
Dùng JWT token đã bắt được từ bước login.
"""

import asyncio
import base64
import json
import uuid
from datetime import date, timedelta
import httpx  # type: ignore[import]

API_BASE = "https://hoadondientu.gdt.gov.vn/api"

ENDPOINTS = {
    # Hóa đơn điện tử
    "ban_ra":  "/query/invoices/sold",
    "mua_vao": "/query/invoices/purchase",
    # Hóa đơn có mã khởi tạo từ máy tính tiền (sco-query)
    "ban_ra_sco":  "/sco-query/invoices/sold",
    "mua_vao_sco": "/sco-query/invoices/purchase",
}

DEFAULT_SORT  = "tdlap:desc"
# 10/2026 GDT từng chặn tìm HĐ máy tính tiền quá 10 ngày: HTTP 400 "Khoảng thời gian
# tìm kiếm không được lớn hơn 10 ngày." — đến 24/12/2026 web GDT tìm được cả 30 ngày.
# Nên tìm cả tháng trước, CHỈ khi bị từ chối mới chia ≤ 10 ngày TÍNH CẢ 2 ĐẦU.
SCO_MAX_DAYS  = 10
PAGE_SIZE     = 50    # server max = 50
MAX_PAGES     = 2000  # chốt chống lặp vô hạn (100.000 HĐ/đợt). Trước là 200 → cắt âm thầm ở 10.000
PAGE_429_WAITS = (5, 10, 20, 40)   # giây chờ giữa các lần thử lại 1 trang khi GDT trả 429


PROGRESS_PREFIX = "[PROGRESS]"


def report_progress(done: int, total: int) -> None:
    """In 1 dòng tiến độ máy-đọc-được; server.py đổi thành {"type":"progress"}
    gửi về web UI (thanh tiến độ Xuất Excel / In PDF) thay vì hiện như log."""
    print(f"{PROGRESS_PREFIX} {done}/{total}")


def _decode_jwt_mst(token: str) -> str | None:
    """Giải mã JWT để lấy MST user (chỉ dùng để log)."""
    try:
        part = token.split(".")[1]
        part += "=" * (4 - len(part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(part))
        return (
            payload.get("mst")
            or payload.get("sub")
            or payload.get("username")
            or payload.get("taxCode")
        )
    except (ValueError, IndexError, KeyError):
        return None


def _build_search_string(params: dict) -> str:
    """
    Tạo RSQL search string từ dict params.
    Không include nmmst — server tự inject từ JWT khi nhận đúng Action/End-Point headers.
    """
    parts = []

    if params.get("tu_ngay"):
        parts.append(f"tdlap=ge={params['tu_ngay']}T00:00:00")
    if params.get("den_ngay"):
        parts.append(f"tdlap=le={params['den_ngay']}T23:59:59")

    # nmmst: MST người mua (dùng cho tab bán ra)
    if params.get("nmmst"):
        parts.append(f"nmmst=={params['nmmst']}")
    # nbmst: MST người bán (dùng cho tab mua vào)
    if params.get("nbmst"):
        parts.append(f"nbmst=={params['nbmst']}")

    if params.get("tthai"):
        parts.append(f"tthai=={params['tthai']}")
    tab       = params.get("tab", "mua_vao")
    ttxly     = str(params.get("ttxly", ""))
    has_nmcccd = bool(params.get("nmcccd"))
    # nmcccd (CCCD người mua): GDT Cassandra lỗi "ALLOW FILTERING" khi kết hợp
    # nmcccd + ttxly + tdlap. Web thực tế bỏ ttxly khi có nmcccd — làm giống vậy.
    if not has_nmcccd:
        if not ttxly and tab != "ban_ra":
            ttxly = "5"   # mua_vao: bắt buộc có ttxly khi không lọc theo nmcccd
        if ttxly:
            parts.append(f"ttxly=={ttxly}")
    elif ttxly == "8" or params.get("invoice_type") == "may_tinh_tien":
        # Máy tính tiền: web GDT vẫn giữ kết quả kiểm tra khi tìm theo CCCD (24/12/2026).
        # Mua vào mặc định ttxly==8; bán ra "Tất cả" thì không gửi.
        sco_ttxly = ttxly or ("8" if tab != "ban_ra" else "")
        if sco_ttxly:
            parts.append(f"ttxly=={sco_ttxly}")
    if params.get("khmshdon"):
        parts.append(f"khmshdon=={params['khmshdon']}")
    if params.get("shdon"):
        parts.append(f"shdon=={params['shdon']}")
    if params.get("khhdon"):
        parts.append(f"khhdon=={params['khhdon']}")
    if has_nmcccd:
        parts.append(f"nmcccd=={params['nmcccd']}")
    # unhiem (ủy nhiệm) không được SCO endpoint hỗ trợ — chỉ thêm cho HDDT.
    is_sco = params.get("invoice_type", "hddt") == "may_tinh_tien"
    if params.get("uynhiem") and not is_sco:
        parts.append("unhiem==1")

    return ";".join(parts)


_ACTION_LABELS = {
    "ban_ra":  "T%C3%ACm%20ki%E1%BA%BFm%20(h%C3%B3a%20%C4%91%C6%A1n%20b%C3%A1n%20ra)",
    "mua_vao": "T%C3%ACm%20ki%E1%BA%BFm%20(h%C3%B3a%20%C4%91%C6%A1n%20mua%20v%C3%A0o)",
}


def _make_headers(token: str, tab: str = "mua_vao") -> dict:
    return {
        "Authorization":   f"Bearer {token}",
        "Accept":          "application/json, text/plain, */*",
        "Accept-Language": "vi,en-US;q=0.9,en;q=0.8",
        "Action":          _ACTION_LABELS.get(tab, _ACTION_LABELS["mua_vao"]),
        "End-Point":       "/tra-cuu/tra-cuu-hoa-don",
        "Origin":          "https://hoadondientu.gdt.gov.vn",
        "Referer":         "https://hoadondientu.gdt.gov.vn/tra-cuu/tra-cuu-hoa-don",
        # priority + request-id: 2 header còn thiếu — nguyên nhân THẬT SỰ của
        # 403 "hành vi không hợp lệ" (test thật xác nhận: chỉ cần thêm đúng 2
        # header này, request-id là UUID ngẫu nhiên bất kỳ, không cần khớp gì
        # cả, header sec-ch-ua/User-Agent Desktop hay Android đều được — xem
        # CLAUDE.md 2026-09-24 "tìm ra nguyên nhân thật của 403").
        "priority":        "u=1, i",
        "request-id":      str(uuid.uuid4()),
        "User-Agent":      (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "sec-ch-ua":          '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile":   "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest":     "empty",
        "sec-fetch-mode":     "cors",
        "sec-fetch-site":     "same-origin",
    }


# ── Captcha tìm kiếm hóa đơn máy tính tiền ────────────────────────────────────
# 24/12/2026: web GDT không còn gửi captcha. App gọi KHÔNG captcha trước, chỉ
# giải khi GDT đòi. Cách GDT đòi hỏi hồi 10/2026:
# Web GDT (đọc từ JS bundle, 2026-10-27): tab máy tính tiền đòi captcha MỚI cho
# MỖI request tìm kiếm — cả lần bấm Tìm kiếm lẫn mỗi lần chuyển trang (state) —
# gửi qua query string &ckey=<key>&cvalue=<chữ>. HĐ điện tử thường, /detail,
# export-xml không cần. Lấy captcha: GET /api/captcha → {"key", "content": "<svg…>"}.
# Mã sai → HTTP 401 "Mã captcha không đúng." (KHÁC 401 token hết hạn).
CAPTCHA_PATH          = "/captcha"
CAPTCHA_OCR_SUBMITS   = 2   # số lần gửi kết quả OCR / 1 trang trước khi hỏi người dùng
CAPTCHA_OCR_FETCHES   = 4   # số ảnh tối đa cho OCR thử / 1 trang (ảnh OCR không chắc thì bỏ, không gửi)
CAPTCHA_MAX_ATTEMPTS  = 10  # trần tổng số lần gửi / 1 trang — chặn vòng lặp vô hạn


class CaptchaCancelled(RuntimeError):
    pass


def _is_transient_500(resp) -> bool:
    """HTTP 500 "Cassandra timeout during read query" — lỗi tạm thời phía GDT,
    gọi lại là được (đã gặp nhiều lần khi tải hàng loạt, xem CLAUDE.md 2026-10-04)."""
    return resp.status_code == 500 and "cassandra timeout" in resp.text.lower()


def _is_captcha_error(resp) -> bool:
    return resp.status_code in (400, 401) and "captcha" in resp.text.lower()


def _demands_captcha(resp) -> bool:
    """GDT từ chối request vì thiếu/sai captcha (thiếu tham số ckey trả HTTP 500)."""
    if _is_captcha_error(resp):
        return True
    text = resp.text.lower() if resp.status_code in (400, 401, 500) else ""
    return "ckey" in text or "cvalue" in text


class RangeTooLong(RuntimeError):
    """GDT từ chối khoảng ngày của HĐ máy tính tiền → tìm lại theo đợt ≤ SCO_MAX_DAYS."""


def _is_range_too_long(resp) -> bool:
    return resp.status_code == 400 and f"lớn hơn {SCO_MAX_DAYS} ngày" in resp.text


class CaptchaSolver:
    """Cấp cặp (ckey, cvalue) cho từng request tìm kiếm SCO: OCR trước, OCR
    không chắc/sai quá CAPTCHA_OCR_SUBMITS lần thì hỏi người dùng qua
    ask_user(svg, message) → str (chữ đã gõ) | None (xin ảnh khác); ask_user
    raise CaptchaCancelled nếu người dùng huỷ. ask_user=None → chỉ OCR.

    Bộ đếm OCR reset sau mỗi trang thành công (gọi accepted()).
    """

    def __init__(self, token: str, ask_user=None, reader=None):
        self.required  = False   # bật khi GDT đòi captcha; giữ đến hết lần tìm
        self._token    = token
        self._ask_user = ask_user
        self._reader   = reader
        self._ocr_submits = 0
        self._ocr_fetches = 0
        self._last_wrong  = False
        self._last_manual = False

    async def _fetch(self, client: httpx.AsyncClient) -> dict:
        headers = _make_headers(self._token)
        headers.pop("Authorization")   # web gọi /api/captcha không kèm JWT
        headers["Action"] = ""
        resp = await client.get(API_BASE + CAPTCHA_PATH, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"Không lấy được captcha từ GDT (HTTP {resp.status_code}): {resp.text[:200]}")
        return resp.json()

    async def get(self, client: httpx.AsyncClient) -> tuple[str, str]:
        while self._reader is not None and self._ocr_submits < CAPTCHA_OCR_SUBMITS \
                and self._ocr_fetches < CAPTCHA_OCR_FETCHES:
            data = await self._fetch(client)
            self._ocr_fetches += 1
            text = await self._reader.read(data["content"])
            if text:
                self._ocr_submits += 1
                self._last_manual = False
                return data["key"], text
            await asyncio.sleep(1)

        if self._ask_user is None:
            raise RuntimeError("Không tự giải được captcha của GDT — hãy thử tìm kiếm lại.")
        message = ("Mã vừa nhập không đúng — vui lòng nhập lại." if self._last_wrong
                   else "Tự động giải captcha không thành công — vui lòng nhập mã trong ảnh.")
        while True:
            data = await self._fetch(client)
            text = await self._ask_user(data["content"], message)
            if text and text.strip():
                self._last_manual = True
                return data["key"], text.strip().upper()
            message = "Ảnh mới — vui lòng nhập mã trong ảnh."

    def wrong(self):
        """Mã vừa gửi bị GDT báo sai (chỉ báo "nhập lại" nếu đó là mã người dùng gõ)."""
        self._last_wrong = self._last_manual

    def accepted(self):
        self._ocr_submits = self._ocr_fetches = 0
        self._last_wrong = False


async def _get_with_retry(ctx: dict, url: str):
    for attempt in range(1, 4):
        try:
            return await ctx["client"].get(url, headers=ctx["headers"])
        except httpx.TransportError as e:
            if attempt == 3:
                raise RuntimeError(
                    "Không kết nối được tới server Tổng cục Thuế "
                    "(hoadondientu.gdt.gov.vn). Server có thể đang quá tải, "
                    "bảo trì hoặc tạm chặn kết nối — vui lòng thử lại sau ít phút."
                ) from e
            print(f"[API] Mất kết nối ({e}) — thử lại lần {attempt + 1}/3 sau 3 giây...")
            await asyncio.sleep(3)


async def _fetch_page(ctx: dict, state: str | None = None) -> tuple[list, int, str | None]:
    """Fetch một trang dùng cursor-based pagination (state). Trả về (rows, total, next_state).

    ctx["captcha"] (CaptchaSolver, chỉ có với endpoint sco-query): mỗi request
    gắn 1 captcha mới; mã sai → lấy captcha khác gửi lại.
    """
    qs = f"sort={DEFAULT_SORT}&size={ctx['size']}&search={ctx['search']}"
    if state:
        qs += f"&state={state}"
    url = f"{ctx['url']}?{qs}"

    solver: CaptchaSolver | None = ctx.get("captcha")

    async def _request():
        if solver is None:
            return await _get_with_retry(ctx, url)
        if not solver.required:
            resp = await _get_with_retry(ctx, url)
            if not _demands_captcha(resp):
                return resp
            solver.required = True
            print("[API] GDT yêu cầu captcha — tự giải bằng OCR.")
        for attempt in range(1, CAPTCHA_MAX_ATTEMPTS + 1):
            ckey, cvalue = await solver.get(ctx["client"])
            resp = await _get_with_retry(ctx, f"{url}&ckey={ckey}&cvalue={cvalue}")
            if not _is_captcha_error(resp):
                if resp.status_code == 200:
                    solver.accepted()
                return resp
            print(f"[API] Captcha '{cvalue}' bị GDT báo sai — lấy captcha khác ({attempt}/{CAPTCHA_MAX_ATTEMPTS})...")
            solver.wrong()
            await asyncio.sleep(1)
        raise RuntimeError(f"Captcha bị báo sai {CAPTCHA_MAX_ATTEMPTS} lần liên tiếp — dừng tìm kiếm.")

    resp = await _request()
    if resp.status_code == 401:
        raise RuntimeError("Token hết hạn hoặc không hợp lệ (401 Unauthorized)")
    for attempt, wait_s in enumerate(PAGE_429_WAITS, 1):
        if resp.status_code != 429:
            break
        print(f"[API] GDT báo gửi quá nhanh (429) — chờ {wait_s} giây rồi thử lại ({attempt}/{len(PAGE_429_WAITS)})...")
        if ctx.get("on_wait"):
            await ctx["on_wait"](wait_s)
        await asyncio.sleep(wait_s)
        resp = await _request()   # SCO: captcha cũ đã dùng → _request() lấy captcha mới
    if resp.status_code == 429:
        raise RuntimeError(
            "Cổng thuế đang giới hạn tần suất truy cập (lỗi 429). "
            "Vui lòng chờ vài phút rồi tìm lại, hoặc chọn khoảng ngày ngắn hơn."
        )
    if _is_transient_500(resp):
        print("[API] GDT lỗi tạm thời (Cassandra timeout) — chờ 3 giây rồi thử lại...")
        await asyncio.sleep(3)
        resp = await _request()
    if solver is not None and _is_range_too_long(resp):
        raise RangeTooLong(f"API lỗi {resp.status_code}: {resp.text[:300]}")
    if resp.status_code != 200:
        raise RuntimeError(f"API lỗi {resp.status_code}: {resp.text[:300]}")

    data  = resp.json()
    rows  = (
        data.get("datas")
        or data.get("data", {}).get("datas")
        or data.get("items")
        or data.get("result")
        or (data if isinstance(data, list) else [])
    )
    total      = int(data.get("total") or resp.headers.get("X-Total-Count", 0) or 0)
    next_state = data.get("state") or None
    return rows, total, next_state


def _split_monthly(tu_ngay: str, den_ngay: str) -> list[tuple[str, str]]:
    """
    Chia khoảng [tu_ngay, den_ngay] (dd/MM/yyyy) thành các đoạn ≤ 1 tháng.
    """
    def parse(s: str) -> date:
        d, m, y = s.split("/")
        return date(int(y), int(m), int(d))

    def fmt(d: date) -> str:
        return d.strftime("%d/%m/%Y")

    start = parse(tu_ngay)
    end   = parse(den_ngay)
    chunks: list[tuple[str, str]] = []

    cur = start
    while cur <= end:
        # Ngày cuối tháng hiện tại
        if cur.month == 12:
            month_end = date(cur.year + 1, 1, 1) - timedelta(days=1)
        else:
            month_end = date(cur.year, cur.month + 1, 1) - timedelta(days=1)
        chunk_end = min(month_end, end)
        chunks.append((fmt(cur), fmt(chunk_end)))
        cur = chunk_end + timedelta(days=1)

    return chunks


def _span_days(tu_ngay: str, den_ngay: str) -> int:
    if not (tu_ngay and den_ngay):
        return 0
    parse = lambda v: date(*map(int, reversed(v.split("/"))))
    return (parse(den_ngay) - parse(tu_ngay)).days + 1


def _split_max_days(tu_ngay: str, den_ngay: str, max_days: int) -> list[tuple[str, str]]:
    """Chia [tu_ngay, den_ngay] (dd/MM/yyyy) thành các đoạn liên tiếp ≤ max_days
    ngày (tính cả 2 đầu). Dùng SAU _split_monthly để mỗi đoạn vẫn nằm trong 1 tháng."""
    start = date(*map(int, reversed(tu_ngay.split("/"))))
    end   = date(*map(int, reversed(den_ngay.split("/"))))
    chunks: list[tuple[str, str]] = []
    cur = start
    while cur <= end:
        chunk_end = min(cur + timedelta(days=max_days - 1), end)
        chunks.append((cur.strftime("%d/%m/%Y"), chunk_end.strftime("%d/%m/%Y")))
        cur = chunk_end + timedelta(days=1)
    return chunks


async def _fetch_range(token: str, params: dict, tu_ngay: str, den_ngay: str,
                       client: httpx.AsyncClient, seen_ids: set,
                       captcha: "CaptchaSolver | None" = None,
                       on_page=None, on_wait=None, start: dict | None = None,
                       max_pages: int = MAX_PAGES) -> tuple[list[dict], int]:
    """Fetch toàn bộ trang trong 1 khoảng thời gian ≤ 1 tháng."""
    chunk_params = {**params, "tu_ngay": tu_ngay, "den_ngay": den_ngay}
    search = _build_search_string(chunk_params)
    tab          = params.get("tab", "mua_vao")
    invoice_type = params.get("invoice_type", "hddt")  # hddt | may_tinh_tien
    size         = int(params.get("size", PAGE_SIZE))

    # ttxly=8 chỉ tồn tại trên SCO endpoint — tự chuyển endpoint nếu cần
    ttxly_val = str(chunk_params.get("ttxly", ""))
    if ttxly_val == "8":
        invoice_type = "may_tinh_tien"

    # Chọn endpoint theo invoice_type
    if invoice_type == "may_tinh_tien":
        endpoint_key = f"{tab}_sco"
    else:
        endpoint_key = tab
    endpoint = ENDPOINTS.get(endpoint_key, ENDPOINTS["mua_vao"])

    print(f"[API] Endpoint: {API_BASE + endpoint}")
    print(f"[API] Khoảng: {tu_ngay} → {den_ngay} | search: {search}")

    ctx = {
        "url":     API_BASE + endpoint,
        "headers": _make_headers(token, tab),
        "search":  search,
        "size":    size,
        "client":  client,
        "captcha": captcha if invoice_type == "may_tinh_tien" else None,
        "on_wait": on_wait,
    }

    results: list[dict] = []
    chunk_total = 0
    # start: tải tiếp từ mốc đã dừng — cursor của trang kế + số dòng đã có trong đợt
    cursor: str | None = (start or {}).get("s")
    loaded = (start or {}).get("n", 0)

    for page_num in range(max_pages):
        if page_num > 0:
            await asyncio.sleep(1)

        rows, total, next_cursor = await _fetch_page(ctx, cursor)
        if page_num == 0:
            chunk_total = total

        if not rows:
            if on_page:
                await on_page([], total, None, loaded)
            break

        new_rows = [r for r in rows if (r.get("id") or r.get("shdon")) not in seen_ids]
        seen_ids.update(r.get("id") or r.get("shdon") for r in new_rows)
        results.extend(new_rows)
        loaded += len(new_rows)
        last = not new_rows or not next_cursor or bool(total and loaded >= total)
        if on_page:
            await on_page(new_rows, total, None if last else next_cursor, loaded)

        print(f"[API]   Trang {page_num + 1}: {len(new_rows)} hóa đơn | khoảng này: {len(results)}")

        if last:
            break

        cursor = next_cursor

    return results, chunk_total


async def fetch_invoice_detail(
    token: str, inv: dict, client: httpx.AsyncClient, tab: str = "mua_vao",
    invoice_type: str = "hddt",
) -> dict | None:
    """Lấy chi tiết 1 hóa đơn (chứa hdhhdvu - danh sách hàng hóa).

    Retry tối đa 3 lần khi gặp lỗi mạng/timeout thoáng qua (httpx.TransportError) —
    trước đây không có retry cho trường hợp này nên chỉ cần 1 request bị timeout
    giữa hàng trăm request tuần tự là mất luôn 1 hóa đơn khỏi Excel, không báo lỗi.

    invoice_type="may_tinh_tien": dùng /sco-query/invoices/detail (cùng pattern với
    endpoint search SCO) — nếu dùng /query/invoices/detail cho hóa đơn SCO thì GDT
    trả HTTP 500 "Không có quyền xem hóa đơn này".
    """
    qs = "&".join(
        f"{k}={v}"
        for k, v in {
            "nbmst":    inv.get("nbmst", ""),
            "khhdon":   inv.get("khhdon", ""),
            "shdon":    inv.get("shdon", ""),
            "khmshdon": inv.get("khmshdon", ""),
        }.items()
        if v
    )
    detail_path = "/sco-query/invoices/detail" if invoice_type == "may_tinh_tien" else "/query/invoices/detail"
    url = f"{API_BASE}{detail_path}?{qs}"
    headers = _make_headers(token, tab)
    label = f"{inv.get('khhdon')}/{inv.get('shdon')}"

    for attempt in range(1, 4):
        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 429 or _is_transient_500(resp):
                if attempt == 3:
                    print(f"[Detail] HTTP {resp.status_code} {label} (đã thử {attempt} lần) — bỏ qua.")
                    return None
                wait_s = 5 * attempt
                print(f"[Detail] HTTP {resp.status_code} {label} — đợi {wait_s}s rồi thử lại lần {attempt + 1}/3...")
                await asyncio.sleep(wait_s)
                continue
            if resp.status_code == 200:
                return resp.json()
            print(f"[Detail] HTTP {resp.status_code} {label}: {resp.text[:200]}")
            return None
        except httpx.TransportError as e:
            if attempt == 3:
                print(f"[Detail] Lỗi mạng {label} (đã thử {attempt} lần): {e!r}")
                return None
            print(f"[Detail] Lỗi mạng {label} ({e!r}) — thử lại lần {attempt + 1}/3...")
            await asyncio.sleep(2)
        except Exception as e:
            print(f"[Detail] Lỗi {label}: {e!r}")
            return None


async def fetch_all_invoice_details(
    token: str,
    cookies: dict,
    invoices: list[dict],
    tab: str = "mua_vao",
    invoice_type: str = "hddt",
) -> tuple[list[dict], list[str]]:
    """Lấy /detail cho toàn bộ danh sách hóa đơn, log tiến độ từng cái.

    Chạy TUẦN TỰ (không concurrency) — đã thử concurrency=3 nhưng GDT giới hạn
    rate theo request đồng thời chặt hơn nhiều so với nhịp tuần tự đều đặn:
    test thực tế 162 hóa đơn, concurrency=3 → 7 lỗi 429 (so với 1 lỗi mạng khi
    tuần tự) và tổng thời gian KHÔNG nhanh hơn (retry 429 ăn hết phần lợi).
    Xem CLAUDE.md mục 2026-06-26 "revert concurrency".

    Returns:
        (details, failed_labels) — details: list dict thành công, đúng thứ tự
        invoices đầu vào; failed_labels: list "khhdon/shdon" của các hóa đơn
        không lấy được (sau khi đã retry trong fetch_invoice_detail).
    """
    details: list[dict] = []
    failed: list[str] = []
    total = len(invoices)

    async with httpx.AsyncClient(timeout=30, cookies=cookies) as client:
        for i, inv in enumerate(invoices, 1):
            label = f"{inv.get('khhdon', '?')}/{inv.get('shdon', '?')}"
            detail = await fetch_invoice_detail(token, inv, client, tab, invoice_type)
            if detail:
                details.append(detail)
                print(f"[Detail] ({i}/{total}) ✓ {label}")
            else:
                failed.append(label)
                print(f"[Detail] ({i}/{total}) ✗ {label} — không lấy được sau khi đã retry")
            report_progress(i, total)
            await asyncio.sleep(0.3)

    print(f"[Detail] Hoàn tất: {len(details)}/{total} hóa đơn lấy được detail.")
    if failed:
        print(f"[Detail] ⚠ Thiếu {len(failed)} hóa đơn: {failed}")

    return details, failed


# Tab mua_vao: server bắt buộc phải có ttxly cụ thể, không cho phép bỏ qua như
# tab ban_ra (xem _build_search_string). "Tất cả" ở UI vì vậy được hiện thực
# bằng cách gọi lần lượt từng giá trị rồi gộp kết quả, không phải 1 request.
#
# Tách riêng theo invoice_type: HDDT dùng ttxly=5,6; SCO dùng ttxly=8. Không
# trộn lẫn — SCO endpoint trả 500 khi nhận ttxly=5,6 và ngược lại.
MUA_VAO_TTXLY_VALUES: dict[str, list[str]] = {
    "hddt":          ["5", "6"],
    "may_tinh_tien": ["8"],
}


def _new_captcha_reader():
    """Import muộn: ddddocr/onnxruntime nặng, chỉ nạp khi thực sự tìm SCO."""
    from captcha import SvgCaptchaReader
    return SvgCaptchaReader()


def _date_chunks(params: dict, split_sco: bool = False) -> tuple[list[tuple[str, str]], bool]:
    """Các đợt ngày phải gọi cho 1 bộ điều kiện, và có phải HĐ máy tính tiền (SCO) không.
    split_sco: GDT đã từ chối khoảng dài → chia ≤ SCO_MAX_DAYS ngày."""
    tu_ngay  = params.get("tu_ngay", "")
    den_ngay = params.get("den_ngay", "")

    # Chia thành các khoảng ≤ 1 tháng
    if tu_ngay and den_ngay:
        chunks = _split_monthly(tu_ngay, den_ngay)
    else:
        chunks = [(tu_ngay, den_ngay)]

    # Cùng điều kiện chọn endpoint SCO với _fetch_range (ttxly=8 tự chuyển sang SCO)
    needs_captcha = params.get("invoice_type", "hddt") == "may_tinh_tien" or str(params.get("ttxly", "")) == "8"

    if split_sco and needs_captcha and tu_ngay and den_ngay:
        chunks = [c for t1, t2 in chunks for c in _split_max_days(t1, t2, SCO_MAX_DAYS)]
    return chunks, needs_captcha


def _is_all_ttxly(params: dict) -> bool:
    """Mua vào + "Tất cả" (không lọc CCCD): phải gọi riêng từng ttxly rồi gộp."""
    return (params.get("tab", "mua_vao") == "mua_vao" and not str(params.get("ttxly", "")).strip()
            and not params.get("nmcccd"))


async def _search_stream(token: str, params: dict, ask_captcha, on_rows, on_wait,
                         resume: dict | None, split_sco: bool = False) -> tuple[list[dict], int]:
    """Như search_invoices_api nhưng trả từng trang. Mỗi (nhóm ttxly, đợt ngày) là
    một "phần": lấy trang đầu của MỌI phần trước để biết tổng số ngay, rồi mới tải
    nốt — số lượt gọi GDT không đổi.

    on_rows(rows, total, total_known, checkpoint, part): total là tổng GDT báo của
    các phần đã xem. checkpoint truyền lại qua resume để tải tiếp đúng chỗ.
    """
    if _is_all_ttxly(params):
        inv = params.get("invoice_type", "hddt")
        groups = [{**params, "ttxly": v} for v in MUA_VAO_TTXLY_VALUES.get(inv, MUA_VAO_TTXLY_VALUES["hddt"])]
    else:
        groups = [params]
    split_sco = split_sco or bool((resume or {}).get("split"))
    parts = [(g, t1, t2) for g in groups for t1, t2 in _date_chunks(g, split_sco)[0]]

    progress = [dict(p) for p in (resume or {}).get("p", [])]
    if len(progress) != len(parts):
        progress = [{"s": None, "n": 0, "t": None, "done": False} for _ in parts]

    needs_captcha = any(_date_chunks(g)[1] for g in groups)
    reader = _new_captcha_reader() if needs_captcha else None
    solver = CaptchaSolver(token, ask_captcha, reader) if needs_captcha else None
    results: list[dict] = []
    seen_ids: set = set()
    order = list(range(len(parts)))
    if needs_captcha and not split_sco:
        # Đợt dài nhất gọi trước: GDT từ chối khoảng dài thì biết ngay khi chưa trả dòng nào
        order.sort(key=lambda k: _span_days(parts[k][1], parts[k][2]), reverse=True)

    try:
        async with httpx.AsyncClient(timeout=30, cookies=params.get("cookies", {})) as client:
            called = False
            for first_round in (True, False):
                for k in order:
                    group, t1, t2 = parts[k]
                    state = progress[k]
                    if state["done"] or (first_round and state["t"] is not None):
                        continue
                    if called:
                        await asyncio.sleep(1)
                    called = True

                    async def on_page(rows, total, next_cursor, loaded, k=k, state=state):
                        if state["t"] is None:
                            state["t"] = total
                        state.update(s=next_cursor, n=loaded, done=not next_cursor)
                        known = [p["t"] for p in progress if p["t"] is not None]
                        await on_rows(rows, sum(known), len(known) == len(parts),
                                      {"p": [dict(p) for p in progress], "split": split_sco}, k)

                    rows, _ = await _fetch_range(
                        token, group, t1, t2, client, seen_ids, captcha=solver,
                        on_page=on_page, on_wait=on_wait, start=state,
                        max_pages=1 if first_round else MAX_PAGES,
                    )
                    results.extend(rows)
    finally:
        if reader is not None:
            await reader.close()

    total = sum(p["t"] or 0 for p in progress)
    print(f"[API] Hoàn tất: {len(results)} hóa đơn (total API: {total}).")
    return results, total


async def search_invoices_api(token: str, params: dict, ask_captcha=None,
                              on_rows=None, on_wait=None, resume: dict | None = None,
                              split_sco: bool = False) -> tuple[list[dict], int]:
    """
    Tìm kiếm hóa đơn qua API. Tự động chia khoảng > 1 tháng thành nhiều request.

    Riêng tab mua_vao với ttxly rỗng ("Tất cả" trên UI): gọi lần lượt
    MUA_VAO_TTXLY_VALUES rồi gộp + dedupe kết quả, vì server không cho phép
    bỏ qua ttxly cho tab này.

    Hóa đơn máy tính tiền: tìm cả tháng, không captcha. GDT đòi captcha thì tự
    giải (sai thì gọi ask_captcha(svg, message) để hỏi người dùng — xem
    CaptchaSolver); GDT từ chối khoảng dài thì tìm lại theo đợt ≤ SCO_MAX_DAYS.
    """
    if params.get("uynhiem") and params.get("invoice_type") == "may_tinh_tien":
        # Web GDT: máy tính tiền + "Hóa đơn ủy nhiệm" hiện 0 kết quả, không gọi máy chủ
        print("[API] Hóa đơn máy tính tiền không có loại ủy nhiệm → 0 kết quả (giống web GDT).")
        return [], 0

    try:
        if on_rows:
            return await _search_stream(token, params, ask_captcha, on_rows, on_wait, resume, split_sco)
        return await _search_all(token, params, ask_captcha, split_sco)
    except RangeTooLong:
        if split_sco:
            raise
        print(f"[API] GDT từ chối khoảng dài với HĐ máy tính tiền → chia đợt ≤ {SCO_MAX_DAYS} ngày và tìm lại")
        return await search_invoices_api(token, params, ask_captcha, on_rows, on_wait, resume, split_sco=True)


async def _search_all(token: str, params: dict, ask_captcha, split_sco: bool) -> tuple[list[dict], int]:
    """Tìm hết rồi trả 1 lần (không stream)."""

    tab   = params.get("tab", "mua_vao")
    ttxly = str(params.get("ttxly", "")).strip()

    # Khi có nmcccd: bỏ qua "Tất cả" recursive logic — gọi 1 request không có ttxly
    # (giống web thực tế; ttxly+nmcccd gây Cassandra ALLOW FILTERING error).
    if tab == "mua_vao" and not ttxly and not params.get("nmcccd"):
        invoice_type = params.get("invoice_type", "hddt")
        ttxly_values = MUA_VAO_TTXLY_VALUES.get(invoice_type, MUA_VAO_TTXLY_VALUES["hddt"])
        print(f"[API] Kết quả kiểm tra = Tất cả ({invoice_type}) → gộp từ các giá trị {ttxly_values}")
        all_results: list[dict] = []
        grand_total = 0
        seen_ids: set = set()
        for v in ttxly_values:
            print(f"[API] -- Tất cả: đang lấy ttxly={v} --")
            rows, total = await _search_all(token, {**params, "ttxly": v}, ask_captcha, split_sco)
            new_rows = [r for r in rows if (r.get("id") or r.get("shdon")) not in seen_ids]
            seen_ids.update(r.get("id") or r.get("shdon") for r in new_rows)
            all_results.extend(new_rows)
            grand_total += total
        print(f"[API] Tổng hợp Tất cả: {len(all_results)} hóa đơn (total API cộng dồn: {grand_total}).")
        return all_results, grand_total

    user_mst = _decode_jwt_mst(token)
    if user_mst:
        print(f"[API] User MST: {user_mst}")

    _inv_type = params.get("invoice_type", "hddt")
    _tab      = params.get("tab", "mua_vao")
    _ep_key   = f"{_tab}_sco" if _inv_type == "may_tinh_tien" else _tab
    url = API_BASE + ENDPOINTS.get(_ep_key, ENDPOINTS["mua_vao"])
    print(f"[API] Endpoint: {url}")

    session_cookies = params.get("cookies", {})
    print(f"[API] Session cookies: {len(session_cookies)} cookies từ login")

    tu_ngay  = params.get("tu_ngay", "")
    den_ngay = params.get("den_ngay", "")

    # Chia thành các khoảng ≤ 1 tháng
    if tu_ngay and den_ngay:
        chunks = _split_monthly(tu_ngay, den_ngay)
    else:
        chunks = [(tu_ngay, den_ngay)]

    # Cùng điều kiện chọn endpoint SCO với _fetch_range (ttxly=8 tự chuyển sang SCO)
    needs_captcha = _inv_type == "may_tinh_tien" or str(params.get("ttxly", "")) == "8"

    if split_sco and needs_captcha and tu_ngay and den_ngay:
        chunks = [c for t1, t2 in chunks for c in _split_max_days(t1, t2, SCO_MAX_DAYS)]
        if len(chunks) > 1:
            print(f"[API] Hóa đơn máy tính tiền: GDT giới hạn ≤ {SCO_MAX_DAYS} ngày/lần → chia thành {len(chunks)} đợt")
    elif len(chunks) > 1:
        print(f"[API] Khoảng > 1 tháng → chia thành {len(chunks)} đợt")

    all_results: list[dict] = []
    grand_total: int = 0
    seen_ids: set = set()

    reader = _new_captcha_reader() if needs_captcha else None
    solver = CaptchaSolver(token, ask_captcha, reader) if needs_captcha else None
    try:
        async with httpx.AsyncClient(timeout=30, cookies=session_cookies) as client:
            for i, (t1, t2) in enumerate(chunks, 1):
                if i > 1:
                    await asyncio.sleep(1)
                if len(chunks) > 1:
                    print(f"[API] Đợt {i}/{len(chunks)}: {t1} → {t2}")
                rows, chunk_total = await _fetch_range(token, params, t1, t2, client, seen_ids, captcha=solver)
                all_results.extend(rows)
                grand_total += chunk_total
    finally:
        if reader is not None:
            await reader.close()

    print(f"[API] Hoàn tất: {len(all_results)} hóa đơn (total API: {grand_total}).")
    return all_results, grand_total
