# Tra cứu Hóa đơn Điện tử

Công cụ tự động tra cứu và tải hóa đơn điện tử từ cổng **hoadondientu.gdt.gov.vn** của Tổng cục Thuế Việt Nam.

---

## Tính năng

- Đăng nhập tự động (giải CAPTCHA bằng AI)
- Tra cứu hóa đơn **mua vào** / **bán ra**
- Lọc theo ngày, trạng thái, ký hiệu, số hóa đơn, MST...
- Hiển thị kết quả trực tiếp trên web, phân trang
- **Xuất Excel** theo template chuẩn (1 dòng/line item)

---

## Cách chạy bằng Docker

### Yêu cầu

- Cài **Docker Desktop**: https://www.docker.com/products/docker-desktop
- Không cần cài Python hay bất kỳ thứ gì khác

### Các bước

**Bước 1 — Tải source code**

Clone hoặc download ZIP từ GitHub về máy, giải nén.

**Bước 2 — Chạy script tự động**

- **Windows**: double-click file `run.bat`
- **Mac / Linux**: chạy lệnh sau trong terminal:

```bash
chmod +x run.sh && ./run.sh
```

Script sẽ tự động:
- Tạo file `.env` nếu chưa có
- Kiểm tra Docker đang chạy
- Build image và khởi động app
- Mở trình duyệt tại http://localhost:8087

> Lần đầu mất **5–10 phút** (build image + tải Chromium ~1.5GB).
> Lần sau khởi động lại chỉ mất vài giây.

**Dừng app**

```bash
docker compose down
```

---

## Sử dụng

1. **Đăng nhập GDT** — nhập tài khoản thuế tại cổng hoadondientu.gdt.gov.vn
2. **Tìm kiếm** — chọn tab Mua vào / Bán ra, điền điều kiện, nhấn Tìm kiếm
3. **Xuất Excel** — nhấn nút **Xuất Excel** để tải file theo template chuẩn

---

## Lưu ý

- File Excel xuất ra được lưu vào thư mục `output/` trên máy của bạn
- Mỗi người chạy **instance riêng** trên máy cá nhân với tài khoản GDT riêng
- **Không** commit file `.env` lên Git (đã có trong `.gitignore`)

---

## Cấu trúc file chính

| File | Vai trò |
|------|---------|
| `server.py` | FastAPI app, WebSocket |
| `runner.py` | Playwright login, search orchestration |
| `api_search.py` | Gọi API tìm kiếm trực tiếp |
| `excel_export.py` | Xuất Excel theo template |
| `login.py` | Playwright: đăng nhập, giải CAPTCHA |
| `captcha.py` | Giải CAPTCHA bằng ddddocr (local) |
| `templates/index.html` | Web UI |
| `Dockerfile` | Build image Docker |
| `docker-compose.yml` | Chạy container |
| `.env.example` | Template cấu hình |
