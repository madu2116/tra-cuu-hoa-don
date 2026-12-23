# Build bản Portable cho Windows

Thư mục này chứa script đóng gói app thành 1 thư mục portable, chạy được trên máy
Windows **không cần cài Python, không cần Docker** — chỉ cần máy đã có sẵn **Google Chrome**.

## Yêu cầu để build (chỉ máy của bạn, không phải máy user)

- Máy **Windows** (PowerShell có sẵn, không cần cài thêm)
- Có **internet** (script tự tải Python embeddable + pip + cài dependencies)
- Không cần quyền admin

## Cách build

Double-click file **`build.bat`** trong thư mục `windows-portable/` — tự chạy
`build_portable.ps1` với quyền bypass sẵn, không cần mở PowerShell gõ lệnh tay.

(Hoặc nếu muốn chạy thủ công: mở PowerShell trong `windows-portable/`, gõ
`powershell -ExecutionPolicy Bypass -File build_portable.ps1`)

Script sẽ tự động:
1. Tải Python 3.10.11 embeddable (~10MB, bản rút gọn chính thức từ python.org)
2. Bật site-packages cho bản embeddable (mặc định bị tắt)
3. Cài `pip` vào đó
4. `pip install -r requirements.txt` (bao gồm `ddddocr`, `onnxruntime`, `opencv`, `playwright`, `fastapi`...)
5. **Không** chạy `playwright install chromium` — vì dùng `BROWSER_CHANNEL=chrome` (Chrome có sẵn trên máy user), không cần tải Chromium riêng (~300MB)
6. Copy source code (`server.py`, `runner.py`, `templates/`, ...) vào `dist/TraCuuHoaDon/app/`
7. Tạo `.env` mặc định (`HEADLESS=true`, `BROWSER_CHANNEL=chrome`)
8. Copy `TraCuuHoaDon.vbs` + `README_USER.txt` vào thư mục gốc; `launcher.py`, `updater.py`, `update.ini` vào `system/`
9. Đóng gói tất cả thành `dist/TraCuuHoaDon-v1.0-portable.zip`

## Output

```
windows-portable/dist/
├── TraCuuHoaDon/                    ← thư mục portable (test thử trước khi gửi)
│   ├── runtime/                     ← Python embeddable + site-packages
│   ├── app/                         ← source code + .env + output/
│   ├── system/                      ← launcher, updater, cấu hình cập nhật
│   ├── TraCuuHoaDon.vbs             ← user double-click file này
│   └── README_USER.txt
└── TraCuuHoaDon-v1.0-portable.zip   ← gửi file này cho user
```

## Test trước khi gửi cho user

Trong `dist/TraCuuHoaDon/`, double-click `TraCuuHoaDon.vbs` (debug: `runtime\python.exe system\launcher.py`). Nếu mở được
`http://localhost:8000` và đăng nhập/tìm kiếm/in PDF chạy bình thường → đóng gói ZIP và gửi.

## Cập nhật version sau (v1.1, v1.2, ...)

Theo quyết định đã chốt: **gửi lại nguyên file ZIP mới**, user xóa thư mục cũ,
giải nén thư mục mới — không cần cơ chế update riêng. Chỉ cần chạy lại
`build_portable.ps1` (script tự dọn `dist/` cũ trước khi build).

## Vì sao chọn Chrome thay vì Chromium riêng của Playwright?

- Chrome hầu hết máy Windows phổ thông đã có sẵn → không cần tải/đóng gói thêm ~300MB Chromium.
- Code đã hỗ trợ qua biến `BROWSER_CHANNEL` trong `.env` (xem `config.py`):
  để rỗng = dùng Chromium riêng (dùng trong Docker), đặt `chrome` = dùng Chrome có sẵn (dùng cho bản portable).
- Nếu máy user **không có Chrome**, app sẽ lỗi khi mở browser ẩn (Playwright) — cần nhắc user cài Chrome trước.
