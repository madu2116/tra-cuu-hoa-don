"""
Web server: FastAPI + WebSocket.

Chạy:
    uvicorn server:app --reload --port 8000
Sau đó mở: http://localhost:8000
"""

import asyncio
import contextvars
import io
import json
import os
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

# Bản portable Windows (launcher.py đặt PORTABLE_MODE=true): bật endpoint
# /api/shutdown để tắt app từ web UI — vì chạy pythonw không có console để đóng.
IS_PORTABLE = os.getenv("PORTABLE_MODE", "").lower() == "true"

# Định danh app trong /api/app-info — launcher.py dùng để nhận đúng phiên của
# CHÍNH app này (app khác cùng dải cổng cũng có /api/app-info, vd udemy-transcript).
APP_ID = "tra-cuu-hoa-don"

from api_search import PROGRESS_PREFIX, CaptchaCancelled, _decode_jwt_mst, fetch_all_invoice_details
from excel_export import generate_excel
from pdf_export import generate_and_merge_pdfs
from runner import run_login, run_search

app = FastAPI()

# Cho phép bookmarklet (chạy trong context hoadondientu.gdt.gov.vn) gọi thẳng
# /api/capture-session trên app đang chạy local — xem mục "Đăng nhập bằng
# Bookmarklet" trong CLAUDE.md. Chỉ mở đúng origin GDT, không mở "*".
app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://hoadondientu.gdt.gov.vn"],
    allow_methods=["POST"],
    allow_headers=["Content-Type"],
)

_TEMPLATES = Path(__file__).parent / "templates"
_HTML       = _TEMPLATES / "index.html"

# ── Per-request log queue (contextvar — safe với concurrent users) ───────────
_log_queue: contextvars.ContextVar[asyncio.Queue | None] = \
    contextvars.ContextVar("_log_queue", default=None)

# ── Cache file tạm chờ download (ws tạo xong → client GET lấy file) ──────────
# {download_id: (created_at, payload)}
_PDF_DOWNLOAD_CACHE: dict[str, tuple[float, list[bytes]]] = {}
_EXCEL_DOWNLOAD_CACHE: dict[str, tuple[float, bytes]] = {}
_DOWNLOAD_CACHE_TTL = 300  # giây — dọn file chưa download sau 5 phút


def _cleanup_cache(cache: dict):
    now = time.time()
    expired = [k for k, (ts, _) in cache.items() if now - ts > _DOWNLOAD_CACHE_TTL]
    for k in expired:
        del cache[k]


class _ContextAwareWriter:
    """stdout writer chuyển print() → queue của request hiện tại (per-context)."""
    def __init__(self, original):
        self._orig = original

    def write(self, text: str):
        q = _log_queue.get()
        if q:
            if text.strip():
                q.put_nowait(text.rstrip())
        else:
            self._orig.write(text)

    def flush(self):
        self._orig.flush()

    def __getattr__(self, name):
        return getattr(self._orig, name)


# Cài 1 lần lúc startup
sys.stdout = _ContextAwareWriter(sys.stdout)


def _friendly_error(e: Exception) -> str:
    """Chuyển lỗi kết nối kỹ thuật thành message tiếng Việt dễ hiểu."""
    if isinstance(e, httpx.TransportError):
        return (
            "Không kết nối được tới server Tổng cục Thuế "
            "(hoadondientu.gdt.gov.vn). Server có thể đang quá tải, "
            "bảo trì hoặc tạm chặn kết nối — vui lòng thử lại sau ít phút."
        )
    return str(e)


# ── Main page ───────────────────────────────────────────────────────────────

@app.get("/")
async def index():
    return HTMLResponse(_HTML.read_text(encoding="utf-8"))


@app.get("/api/app-info")
async def app_info():
    """Client dùng để biết có hiện nút 'Tắt ứng dụng' không (chỉ bản portable);
    launcher.py dùng "app" để nhận ra phiên đang chạy."""
    return {"app": APP_ID, "portable": IS_PORTABLE}


@app.post("/api/shutdown")
async def api_shutdown():
    """Tắt server — chỉ bản portable (Docker chạy nhiều user + restart policy,
    không cho tắt từ web)."""
    if not IS_PORTABLE:
        return JSONResponse(status_code=403, content={"error": "Chỉ khả dụng ở bản portable."})

    def _die():
        time.sleep(0.5)   # kịp trả response cho client trước khi thoát
        os._exit(0)

    threading.Thread(target=_die, daemon=True).start()
    return {"ok": True}


# ── Log streaming helper ────────────────────────────────────────────────────

def _log_to_message(msg: str) -> dict:
    """Dòng "[PROGRESS] 3/40" (api_search.report_progress) → {"type":"progress"}
    cho thanh tiến độ; mọi dòng khác là log bình thường."""
    if msg.startswith(PROGRESS_PREFIX):
        try:
            done, total = msg[len(PROGRESS_PREFIX):].strip().split("/")
            return {"type": "progress", "done": int(done), "total": int(total)}
        except ValueError:
            pass
    return {"type": "log", "text": msg}


async def _stream_logs(ws: WebSocket, queue: asyncio.Queue):
    while True:
        msg = await queue.get()
        if msg is None:
            break
        try:
            await ws.send_json(_log_to_message(msg))
        except Exception:
            break


async def _run_with_log_stream(ws: WebSocket, coro):
    queue: asyncio.Queue = asyncio.Queue()
    token = _log_queue.set(queue)
    drain = asyncio.create_task(_stream_logs(ws, queue))
    try:
        result = await coro
        queue.put_nowait(None)
        await drain
        return result
    except BaseException:
        # Kể cả CancelledError (người dùng bấm Hủy) — đóng drain, không để treo.
        queue.put_nowait(None)
        await drain
        raise
    finally:
        _log_queue.reset(token)


class OperationCancelled(Exception):
    """Người dùng bấm Hủy (hoặc đóng tab) khi đang Xuất Excel / In PDF."""


async def _run_cancellable(ws: WebSocket, coro):
    """Chạy coro (kèm stream log) và đồng thời nghe ws: client gửi
    {"type":"cancel"} hoặc ngắt kết nối → hủy coro ngay (không gọi GDT tiếp),
    raise OperationCancelled. Chỉ dùng cho endpoint không đọc ws giữa chừng
    (/ws/search đọc ws để hỏi captcha nên không dùng được)."""
    work = asyncio.ensure_future(_run_with_log_stream(ws, coro))

    async def _watch():
        while True:
            try:
                msg = json.loads(await ws.receive_text())
            except (WebSocketDisconnect, RuntimeError):
                return
            except ValueError:
                continue
            if msg.get("type") == "cancel":
                return

    watcher = asyncio.ensure_future(_watch())
    try:
        done, _ = await asyncio.wait({work, watcher}, return_when=asyncio.FIRST_COMPLETED)
    except BaseException:
        work.cancel()
        watcher.cancel()
        raise
    if work in done:
        watcher.cancel()
        return work.result()
    work.cancel()
    try:
        await work
    except BaseException:
        pass
    raise OperationCancelled()


async def _send_cancelled(ws: WebSocket):
    try:
        await ws.send_json({"type": "cancelled"})
    except Exception:
        pass


# ── Bookmarklet login (thay thế Playwright — xem CLAUDE.md 2026-09-24) ──────
# Playwright/CDP bị WAF GDT phát hiện và chặn ngay từ bước đăng nhập (đã test
# thật, xác nhận nhiều lần), trong khi token/cookie lấy từ phiên đăng nhập TAY
# thật của user (qua bookmarklet đọc document.cookie) gọi httpx bình thường
# không bị chặn. _PENDING_CAPTURE là "hộp thư tạm" 1 slot — bookmarklet POST
# vào, tab app đang mở poll để lấy ra rồi tự lưu theo MST (hỗ trợ multi-account
# phía client, xem templates/index.html).
_PENDING_CAPTURE: dict | None = None
_CAPTURE_TTL = 60  # giây — quá hạn thì bỏ, tránh tab app cũ lấy nhầm phiên nguội


@app.post("/api/capture-session")
async def capture_session(request: Request):
    global _PENDING_CAPTURE
    body        = await request.json()
    raw_cookies = body.get("cookies", "")

    cookies: dict[str, str] = {}
    for part in raw_cookies.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            cookies[k] = v

    token = cookies.get("jwt")
    if not token:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": "Không tìm thấy cookie 'jwt' — hãy đăng nhập GDT trước rồi thử lại."},
        )

    mst = _decode_jwt_mst(token) or "?"
    _PENDING_CAPTURE = {"token": token, "cookies": cookies, "mst": mst, "ts": time.time()}
    return {"ok": True, "mst": mst}


@app.get("/api/capture-session/poll")
async def poll_capture_session():
    global _PENDING_CAPTURE
    if _PENDING_CAPTURE and (time.time() - _PENDING_CAPTURE["ts"]) < _CAPTURE_TTL:
        data = _PENDING_CAPTURE
        _PENDING_CAPTURE = None
        return {"token": data["token"], "cookies": data["cookies"], "mst": data["mst"]}
    return {"token": None}


# ── /ws/login ──────────────────────────────────────────────────────────────
@app.websocket("/ws/login")
async def ws_login(ws: WebSocket):
    await ws.accept()
    try:
        params   = json.loads(await ws.receive_text())
        username = params.get("username", "")
        password = params.get("password", "")

        token, cookies = await _run_with_log_stream(ws, run_login(username, password))
        await ws.send_json({"type": "token", "token": token, "cookies": cookies})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "text": _friendly_error(e)})
        except Exception:
            pass


# ── /ws/export-excel ───────────────────────────────────────────────────────
@app.websocket("/ws/export-excel")
async def ws_export_excel(ws: WebSocket):
    """Lấy /detail cho từng hóa đơn (có retry), stream log realtime, tạo Excel
    rồi trả download_id. Gửi kèm total_search/total_detail/total_rows để
    người dùng tự đối chiếu nếu có chênh lệch (nghi thiếu dữ liệu)."""
    await ws.accept()
    try:
        body         = json.loads(await ws.receive_text())
        token        = body.get("token", "")
        cookies      = body.get("cookies", {})
        invoices     = body.get("invoices", [])
        tu_ngay      = body.get("tu_ngay", "")
        den_ngay     = body.get("den_ngay", "")
        tab          = body.get("tab", "mua_vao")
        invoice_type = body.get("invoice_type", "hddt")

        async def _build():
            details, failed = await fetch_all_invoice_details(token, cookies, invoices, tab, invoice_type)
            excel_bytes, row_count = generate_excel(details, tu_ngay, den_ngay, tab)
            return excel_bytes, len(details), row_count, failed

        excel_bytes, total_detail, total_rows, failed = await _run_cancellable(ws, _build())

        _cleanup_cache(_EXCEL_DOWNLOAD_CACHE)
        download_id = uuid.uuid4().hex
        _EXCEL_DOWNLOAD_CACHE[download_id] = (time.time(), excel_bytes)
        await ws.send_json({
            "type":         "done",
            "download_id":  download_id,
            "total_search": len(invoices),
            "total_detail": total_detail,
            "total_rows":   total_rows,
            "failed":       failed,
        })

    except OperationCancelled:
        await _send_cancelled(ws)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "text": _friendly_error(e)})
        except Exception:
            pass


# ── /api/export-excel/download/{id} ───────────────────────────────────────
@app.get("/api/export-excel/download/{download_id}")
async def api_export_excel_download(download_id: str):
    entry = _EXCEL_DOWNLOAD_CACHE.pop(download_id, None)
    if not entry:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=404, content={"error": "File không tồn tại hoặc đã hết hạn."})

    _, excel_bytes = entry
    return StreamingResponse(
        io.BytesIO(excel_bytes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="hoa_don.xlsx"'},
    )


# ── /ws/print-pdf ──────────────────────────────────────────────────────────
@app.websocket("/ws/print-pdf")
async def ws_print_pdf(ws: WebSocket):
    """Tạo PDF, stream log ✓/✗ từng hóa đơn realtime, xong thì trả download_id."""
    await ws.accept()
    try:
        body         = json.loads(await ws.receive_text())
        token        = body.get("token", "")
        cookies      = body.get("cookies", {})
        invoices     = body.get("invoices", [])
        tab          = body.get("tab", "mua_vao")
        invoice_type = body.get("invoice_type", "hddt")

        merged_pdfs = await _run_cancellable(
            ws, generate_and_merge_pdfs(token, cookies, invoices, tab, invoice_type)
        )

        if not merged_pdfs:
            await ws.send_json({"type": "error", "text": "Không tạo được PDF nào."})
            return

        _cleanup_cache(_PDF_DOWNLOAD_CACHE)
        download_id = uuid.uuid4().hex
        _PDF_DOWNLOAD_CACHE[download_id] = (time.time(), merged_pdfs)
        await ws.send_json({
            "type":        "done",
            "download_id": download_id,
            "batches":     len(merged_pdfs),
        })

    except OperationCancelled:
        await _send_cancelled(ws)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "text": _friendly_error(e)})
        except Exception:
            pass


# ── /api/print-pdf/download/{id} ──────────────────────────────────────────
@app.get("/api/print-pdf/download/{download_id}")
async def api_print_pdf_download(download_id: str):
    entry = _PDF_DOWNLOAD_CACHE.pop(download_id, None)
    if not entry:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=404, content={"error": "File không tồn tại hoặc đã hết hạn."})

    _, merged_pdfs = entry

    if len(merged_pdfs) == 1:
        return StreamingResponse(
            io.BytesIO(merged_pdfs[0]),
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="hoa_don.pdf"'},
        )

    # Nhiều batch → trả ZIP chứa các PDF
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, pdf_bytes in enumerate(merged_pdfs, 1):
            zf.writestr(f"hoa_don_batch_{i}.pdf", pdf_bytes)
    zip_buf.seek(0)
    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="hoa_don_pdf.zip"'},
    )


# ── /ws/search ─────────────────────────────────────────────────────────────
@app.websocket("/ws/search")
async def ws_search(ws: WebSocket):
    await ws.accept()
    try:
        params = json.loads(await ws.receive_text())

        # HĐ máy tính tiền: OCR không giải được captcha → hỏi người dùng qua chính
        # websocket này (chỉ coroutine này đọc ws sau message đầu, không tranh chấp).
        async def ask_captcha(svg: str, message: str) -> str | None:
            await ws.send_json({"type": "captcha", "svg": svg, "message": message})
            reply = json.loads(await ws.receive_text())
            if reply.get("type") == "captcha_cancel":
                raise CaptchaCancelled("Đã huỷ tìm kiếm (không nhập captcha).")
            if reply.get("type") == "captcha_refresh":
                return None
            return reply.get("cvalue", "")

        results, total = await _run_with_log_stream(ws, run_search(params, ask_captcha))
        await ws.send_json({"type": "done", "results": results, "total": total})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "text": _friendly_error(e)})
        except Exception:
            pass
