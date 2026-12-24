# Tra cứu Hóa đơn Điện tử

Công cụ tra cứu, xuất Excel và in PDF hóa đơn điện tử từ cổng **hoadondientu.gdt.gov.vn** của Tổng cục Thuế Việt Nam, chạy ngay trên máy của bạn.

> ⚠️ **Miễn trừ trách nhiệm**
>
> - Đây là công cụ **không chính thức**, không thuộc và không được Tổng cục Thuế bảo trợ.
> - **Chỉ dùng cho tài khoản và hóa đơn của chính bạn**, hoặc của đơn vị đã ủy quyền cho bạn. Không dùng để truy cập tài khoản hay dữ liệu của người khác khi chưa được phép.
> - Số liệu trong file Excel/PDF chỉ để **tham khảo**. Một số trường hợp đặc biệt (chiết khấu, giảm thuế…) có thể tính lệch; hãy đối chiếu với cổng GDT trước khi dùng cho kê khai, báo cáo.
> - Việc truy cập tự động có thể khiến GDT tạm chặn tài khoản/IP nếu gọi quá dày. Người dùng tự chịu trách nhiệm khi sử dụng.
> - Phần mềm được cung cấp "nguyên trạng" (AS IS), không kèm bất kỳ bảo đảm nào — xem [LICENSE](LICENSE).

---

## Tính năng

- Tra cứu hóa đơn **mua vào** / **bán ra**, hóa đơn điện tử và hóa đơn máy tính tiền
- Lọc theo ngày, trạng thái, ký hiệu, số hóa đơn, MST…
- **Xuất Excel** theo template (1 dòng/hàng hóa), có cột đối chiếu tổng với GDT
- **In PDF** hàng loạt
- **Excel bảng kê** (1 dòng/hóa đơn, xuất ngay từ kết quả tìm) và **tải XML** hàng loạt (ZIP)
- **Xem / tải từng hóa đơn** (PDF, XML) ngay trên dòng
- Dữ liệu chỉ nằm trên máy bạn, không gửi đi đâu ngoài cổng GDT

---

## Cài đặt cho người dùng (Windows)

Yêu cầu: máy đã cài **Google Chrome**. Không cần cài Python.

1. Vào trang [Releases](../../releases), tải file `TraCuuHoaDon-vX.Y-portable.zip` mới nhất.
   **Không tải "Source code (zip)"** — đó là mã nguồn cho lập trình viên, không chạy được bằng double-click.
2. Giải nén ra một thư mục cố định (ví dụ `D:\TraCuuHoaDon`).
3. Double-click `TraCuuHoaDon.vbs`. Trình duyệt sẽ tự mở ứng dụng.

Mỗi lần mở, ứng dụng tự kiểm tra bản mới trên GitHub và **hỏi trước** khi cập nhật.

> Zip và file `.vbs` không có chữ ký số nên Windows SmartScreen hoặc antivirus có thể cảnh báo. Chỉ tải từ trang Releases của repo này.

---

## Sử dụng

1. **Đăng nhập** — làm theo hướng dẫn ở bước ① trên trang (đăng nhập cổng GDT trên trình duyệt rồi bấm bookmarklet).
2. **Tìm kiếm** — chọn loại hóa đơn, tab Mua vào / Bán ra, điền điều kiện, bấm Tìm kiếm.
3. **Xuất file** (Excel bảng kê, Excel chi tiết, PDF, XML) — từ bảng kết quả.

---

## Dành cho lập trình viên

Cần Python 3.10 trở lên. Lệnh PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\playwright install chromium
Copy-Item .env.example .env
.venv\Scripts\python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

Chạy test: `python -m pytest tests/`. Build bản portable: xem `windows-portable/README.md`.

| File | Vai trò |
|------|---------|
| `server.py` | FastAPI app, WebSocket |
| `runner.py` | Playwright login, điều phối tìm kiếm |
| `api_search.py` | Gọi API tìm kiếm của GDT |
| `excel_export.py` | Xuất Excel theo template |
| `pdf_export.py` | In PDF hàng loạt |
| `login.py` / `captcha.py` | Đăng nhập, giải CAPTCHA (ddddocr, chạy local) |
| `templates/index.html` | Web UI |
| `windows-portable/` | Build bản portable + launcher/updater |

---

## Góp ý

Gửi mail tới [lienhe@madu.id.vn](mailto:lienhe@madu.id.vn). Báo lỗi thì hãy mô tả lỗi, có thể gửi kèm nhật ký: trên trang web bấm "Xem nhật ký chi tiết" rồi "Tải về"; lỗi không mở được ứng dụng thì gửi file `app.log`. Nhật ký có thể chứa MST và số hóa đơn, hãy xem qua trước khi gửi.

## Giấy phép

[MIT](LICENSE)
