"""
launcher.py — khởi động bản portable KHÔNG hiện cửa sổ console.

Nằm trong system/, được TraCuuHoaDon.vbs chạy bằng runtime\\pythonw.exe (GUI subsystem, không có
console). Chạy bằng runtime\python.exe system\launcher.py = chế độ debug (thấy log).

Luồng:
  1. pythonw không có stdout → redirect toàn bộ print/log vào app.log (ghi đè
     mỗi lần chạy) để vẫn debug được khi cần.
  2. Quét PORT_PREFERRED..PORT_PREFERRED+9: nếu đang có phiên nào của chính app
     → chỉ mở browser vào phiên đó, tránh chạy trùng 2 server.
  3. Tìm port trống đầu tiên trong dải — nếu cổng ưu tiên bận thì dùng cổng kế.
  4. Chạy updater (hỏi update bằng dialog Windows — hoạt động tốt không cần console).
  5. Mở NGAY trang chờ loading.html (file local, tự ghi) — user thấy app đang
     khởi động thay vì vài giây không có phản hồi gì; trang tự poll server và
     chuyển sang app khi sẵn sàng. Ghi file lỗi → quay về cách cũ: poll HTTP
     rồi mới mở browser.
  6. Chạy uvicorn TRONG process này, đặt PORTABLE_MODE=true để server bật
     endpoint /api/shutdown — user tắt app bằng nút "Tắt ứng dụng" trên web UI.
"""

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

HERE          = Path(__file__).resolve().parent   # <gói>/system
ROOT          = HERE.parent                       # thư mục người dùng giải nén
APP_DIR       = ROOT / "app"
LOG           = ROOT / "app.log"
PORT_PREFERRED = 8087
PORT_RANGE     = range(PORT_PREFERRED, PORT_PREFERRED + 10)  # 8087–8096
APP_ID         = "tra-cuu-hoa-don"   # khớp server.APP_ID

# pythonw: sys.stdout/stderr trên 1 số máy là None (giả định cũ), nhưng đã
# xác nhận thực tế trên máy thật vẫn là TextIOWrapper thường nhưng ENCODING
# LÀ cp1252 (codepage console mặc định Windows, không encode được tiếng
# Việt) → print() dòng đầu tiên crash ngay, im lặng (pythonw không có
# console để hiện lỗi), app không bao giờ chạy tới uvicorn. Nhận diện qua
# tên executable (đáng tin hơn suy đoán is None) thay vì chỉ check None.
_IS_PYTHONW = Path(sys.executable).name.lower() == "pythonw.exe"
if _IS_PYTHONW or sys.stdout is None or sys.stderr is None:
    _log_f = open(LOG, "w", encoding="utf-8", buffering=1)
    sys.stdout = _log_f
    sys.stderr = _log_f
else:
    # Console thật (python.exe launcher.py) — ép UTF-8 phòng khi chcp không áp dụng hết
    # cho luồng stdout của Python (vd chạy trực tiếp python.exe, bỏ qua
    # chcp 65001).
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _is_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _is_our_app_info(data) -> bool:
    """/api/app-info có phải của TraCuuHoaDon không.

    Bản cũ chỉ check "có key portable" → nhận nhầm udemy-transcript (Docker,
    cổng 8096 — nằm trong dải quét) trả {"app": "udemy-transcript", "portable":
    false}: mở nhầm app khác VÀ updater luôn tưởng app đang chạy nên không bao
    giờ cập nhật (CLAUDE.md 2026-10-27). Server cũ (trước khi có "app") trả
    đúng {"portable": …} → vẫn nhận, để lần update chuyển tiếp không lỗi.
    """
    if not isinstance(data, dict):
        return False
    if "app" in data:
        return data["app"] == APP_ID
    return set(data) == {"portable"}


def _our_app_on_port(port: int) -> bool:
    """Trả True nếu cổng đang chạy ĐÚNG là TraCuuHoaDon."""
    try:
        import urllib.request
        import json as _json
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/app-info",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=2) as resp:
            return _is_our_app_info(_json.loads(resp.read()))
    except Exception:
        return False


def _find_running_instance() -> int | None:
    """Trả port nếu app đang chạy sẵn trên bất kỳ cổng nào trong dải."""
    for port in PORT_RANGE:
        if _is_port_open(port) and _our_app_on_port(port):
            return port
    return None


def _find_free_port() -> int | None:
    """Trả cổng trống đầu tiên trong dải, hoặc None nếu tất cả đều bận."""
    for port in PORT_RANGE:
        if not _is_port_open(port):
            return port
    return None


LOADING_PAGE = HERE / "loading.html"

# Trang chờ: mở ngay khi bắt đầu khởi động server (import playwright/ddddocr
# mất vài giây). fetch no-cors từ file:// tới http://localhost: server chưa
# lên → reject (connection refused); lên rồi → resolve (opaque) → chuyển trang.
_LOADING_HTML = """<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8">
<title>Đang khởi động — Tra cứu Hóa đơn</title>
<style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
  font-family:"Segoe UI",Arial,sans-serif;background:#f3f4f7;color:#2b2d33}
.box{text-align:center;max-width:420px;padding:24px}
.spin{width:36px;height:36px;margin:0 auto 18px;border:4px solid #e2e4e9;
  border-top-color:#9a1f1f;border-radius:50%;animation:r 1s linear infinite}
@keyframes r{to{transform:rotate(360deg)}}
h1{font-size:18px;margin:0 0 8px}p{font-size:14px;color:#5b5e66;margin:0;line-height:1.6}
.err{color:#a31c27}
</style></head><body><div class="box">
<div class="spin" id="spin"></div>
<h1 id="t">Đang khởi động Tra cứu Hóa đơn…</h1>
<p id="m">Thường mất 5–15 giây. Trang sẽ tự chuyển khi sẵn sàng.</p>
</div><script>
var URL_APP = "http://localhost:__PORT__/", start = Date.now();
function check() {
  fetch(URL_APP + "api/app-info", {mode: "no-cors", cache: "no-store"})
    .then(function () { location.replace(URL_APP); })
    .catch(function () {
      if (Date.now() - start > 120000) {
        document.getElementById("spin").style.display = "none";
        document.getElementById("t").textContent = "Ứng dụng chưa khởi động được";
        var m = document.getElementById("m");
        m.className = "err";
        m.textContent = "Hãy đóng tab này, mở lại TraCuuHoaDon.vbs. Nếu vẫn lỗi, gửi file app.log trong thư mục ứng dụng tới lienhe@madu.id.vn.";
        return;
      }
      setTimeout(check, 700);
    });
}
check();
</script></body></html>
"""


def _render_loading_page(port: int) -> str:
    return _LOADING_HTML.replace("__PORT__", str(int(port)))


def _open_loading_page(port: int) -> bool:
    """Ghi + mở trang chờ. Trả False nếu không làm được (để dùng cách cũ)."""
    try:
        LOADING_PAGE.write_text(_render_loading_page(port), encoding="utf-8")
        return bool(webbrowser.open(LOADING_PAGE.as_uri()))
    except Exception as e:
        print(f"[Launcher] ⚠ Không mở được trang chờ ({e!r}) — đợi server rồi mới mở browser.")
        return False


def _open_browser_when_ready(port: int, timeout_s: int = 30):
    for _ in range(timeout_s * 2):
        if _our_app_on_port(port):
            webbrowser.open(f"http://localhost:{port}")
            return
        time.sleep(0.5)
    print(f"[Launcher] ⚠ Server không sẵn sàng sau {timeout_s}s — không tự mở được browser.")


def main():
    print("[Launcher] Khởi động Tra cứu Hóa đơn (portable)...")

    # Kiểm tra cập nhật TRƯỚC (chạy dù app đang chạy hay chưa).
    # Nếu app đang chạy sẵn và có bản mới → thông báo user tắt app rồi mở lại,
    # không cố apply (file đang dùng không thể ghi đè).
    sys.path.insert(0, str(HERE))
    running_port = _find_running_instance()
    try:
        import updater as _updater
        if running_port:
            _updater.run(app_is_running=True)
        else:
            _updater.run()
    except Exception as e:
        print(f"[Launcher] ⚠ Lỗi updater ({e!r}) — bỏ qua, khởi động bản hiện tại.")

    # Nếu app đã chạy sẵn trên bất kỳ cổng nào → chỉ mở browser
    if running_port:
        print(f"[Launcher] App đang chạy sẵn trên port {running_port} — chỉ mở browser.")
        webbrowser.open(f"http://localhost:{running_port}")
        return

    # Tìm cổng trống để khởi động
    port = _find_free_port()
    if port is None:
        msg = f"Tất cả cổng từ {PORT_PREFERRED} đến {PORT_PREFERRED + 9} đều đang bận.\n\nHãy đóng bớt ứng dụng rồi chạy lại."
        print(f"[Launcher] ⚠ {msg}")
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            0, msg, "Tra cứu Hóa đơn — Lỗi khởi động", 0x30,
        )
        return

    if port != PORT_PREFERRED:
        print(f"[Launcher] Port {PORT_PREFERRED} bận — dùng port {port} thay thế.")

    # Chạy server trong process này (app/ chứa .env và source)
    os.chdir(APP_DIR)
    sys.path.insert(0, str(APP_DIR))
    os.environ["PORTABLE_MODE"] = "true"

    if not _open_loading_page(port):
        threading.Thread(target=_open_browser_when_ready, args=(port,), daemon=True).start()

    import uvicorn
    from server import app
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    main()
