# CLAUDE.md — Dự án Tra cứu Hóa đơn Điện tử

## Mô tả dự án

Công cụ tự động tra cứu và tải hóa đơn điện tử từ cổng **hoadondientu.gdt.gov.vn** của Tổng cục Thuế Việt Nam.

**Luồng hoạt động:**
1. Playwright đăng nhập (giải CAPTCHA bằng ddddocr), bắt JWT token + session cookies
2. FastAPI + WebSocket phục vụ web UI, stream log realtime
3. httpx gọi trực tiếp API `:30000` để tìm kiếm hóa đơn (không qua Playwright)
4. Kết quả hiển thị trong bảng, xuất CSV, tải PDF

---

## Cấu trúc file

| File | Vai trò |
|------|---------|
| `server.py` | FastAPI app, 2 WebSocket endpoint: `/ws/login`, `/ws/search` |
| `runner.py` | `run_login()` → Playwright login + bắt JWT + cookies; `run_search()` → gọi API |
| `api_search.py` | Gọi API tìm kiếm trực tiếp, chia tháng, phân trang, dedup; `CaptchaSolver` chỉ giải captcha khi GDT đòi; SCO chỉ chia ≤ 10 ngày khi GDT từ chối |
| `login.py` | Playwright: đóng modal, click đăng nhập, giải CAPTCHA, submit |
| `captcha.py` | ddddocr giải CAPTCHA local (không dùng cloud API): ảnh PNG đăng nhập + `SvgCaptchaReader` cho captcha SVG tìm kiếm HĐ máy tính tiền (cần Chrome để render) |
| `config.py` | Biến môi trường: LOGIN_URL, HEADLESS, SLOW_MO, OUTPUT_DIR |
| `templates/index.html` | Web UI: login, form tìm kiếm, log console, bảng kết quả |
| `windows-portable/` | Bản portable: `.vbs` ở gốc gói, launcher/updater trong `system/` |

---

## API tìm kiếm hóa đơn

**Base URL:** `https://hoadondientu.gdt.gov.vn:30000`

| Tab | Endpoint |
|-----|----------|
| Mua vào | `GET /query/invoices/purchase` |
| Bán ra | `GET /query/invoices/sold` |

**Query params quan trọng:**
```
sort=tdlap:desc          # BẮT BUỘC dùng dấu : không phải liền chữ
size=50                  # Server max = 50, min required per request
search=<RSQL string>     # Xem bên dưới
page=0                   # 0-indexed
```

**RSQL search string** (các điều kiện nối bằng `;`):
```
tdlap=ge=dd/MM/yyyyT00:00:00   # từ ngày
tdlap=le=dd/MM/yyyyT23:59:59   # đến ngày
tthai==<1-6>                    # trạng thái hóa đơn (BẮT BUỘC nếu lọc)
ttxly==5                        # kết quả kiểm tra (mặc định =5, BẮT BUỘC)
khmshdon==<value>               # ký hiệu mẫu số
shdon==<value>                  # số hóa đơn
khhdon==<value>                 # ký hiệu hóa đơn
nmmst==<mst>                    # MST người mua
```

**Headers bắt buộc:**
```
Authorization: Bearer <JWT>
Action: T%C3%ACm%20ki%E1%BA%BFm%20(h%C3%B3a%20%C4%91%C6%A1n%20mua%20v%C3%A0o)
End-Point: /tra-cuu/tra-cuu-hoa-don
Accept-Language: vi
Origin: https://hoadondientu.gdt.gov.vn
```

> **Lưu ý quan trọng:** Server inject tự động `nmmst=in=(mst)` từ JWT. Nếu RSQL thiếu `ttxly`, server tạo RSQL invalid → HTTP 500.

**Giới hạn server:**
- `size` tối đa = 50
- Khoảng thời gian tối đa = 1 tháng (400 nếu vượt) — HĐ máy tính tiền (`sco-query`): 10/2026 từng giới hạn ≤ 10 ngày + captcha mỗi trang (`&ckey=&cvalue=`); 24/12/2026 web GDT đã bỏ cả hai (xem Changelog)
- Rate limit: 429 nếu request quá nhanh → trang danh sách thử lại 4 lần (chờ 5/10/20/40 giây), chi tiết 3 lần (5/10 giây)

---

## Mapping dropdown

**Trạng thái hóa đơn (`tthai`):**
| Value | Label |
|-------|-------|
| 1 | Hóa đơn mới |
| 2 | Hóa đơn thay thế |
| 3 | Hóa đơn điều chỉnh |
| 4 | Hóa đơn đã bị thay thế |
| 5 | Hóa đơn đã bị điều chỉnh |
| 6 | Hóa đơn đã bị hủy |

**Kết quả kiểm tra (`ttxly`):**
| Value | Label |
|-------|-------|
| 5 | Đã cấp mã hóa đơn *(mặc định)* |
| 6 | Cục Thuế đã nhận không mã |
| 8 | Cục Thuế đã nhận hóa đơn có mã khởi tạo từ máy tính tiền |

---

## Các vấn đề đã debug & giải pháp

| Vấn đề | Nguyên nhân | Giải pháp |
|--------|-------------|-----------|
| HTTP 500 "is invalid" | `sort=tdlapdesc` (sai), thiếu `ttxly` | Đổi `sort=tdlap:desc`, luôn include `ttxly` |
| HTTP 500 "is invalid" | `Action` header encoding sai (`%8F` thay vì `%BF`) | Fix encoding: `ki%E1%BA%BFm` |
| HTTP 400 "không lớn hơn 1 tháng" | Search range > 1 tháng | Tự động chia thành nhiều chunk ≤ 1 tháng |
| HTTP 500 "parameter 'ckey' ... not present" / 401 "Mã captcha không đúng." | SCO search đòi captcha (10/2026) | Gọi không captcha trước; GDT đòi thì `CaptchaSolver`: OCR → hỏi người dùng |
| HTTP 400 "không được lớn hơn 10 ngày" | SCO search > 10 ngày (10/2026) | `RangeTooLong` → tìm lại, `_split_max_days(…, SCO_MAX_DAYS)` |
| HTTP 500 "size phải ≤ 50" | Gửi `size=1000` | Giới hạn `size=50` |
| Loop vô tận | Server không hỗ trợ `page` pagination, trả cùng data | Dedup bằng invoice ID, detect loop |
| Kết quả thiếu data | `size` UI (display) override API size | Tách rời: API size=50 cứng, UI pageSize chỉ cho display |

---

## Rules khi thay đổi code

> **BẮT BUỘC:** Mỗi khi có thay đổi code, cập nhật phần **Changelog** bên dưới với:
> - Ngày thay đổi
> - File bị thay đổi
> - Mô tả ngắn gọn nội dung thay đổi

---

## Changelog

### 2026-12-24 (nhận ra bookmark cũ)
- Bookmark mới gửi `v:2` (`BOOKMARK_VERSION` trong server.py, phải khớp templates/index.html; tăng khi đổi code bookmarklet). Thiếu/khác → vẫn kết nối, nhắc kéo lại.
- Cổng của lần kết nối gần nhất lưu ở `output/bookmark.json`; app portable mở ở cổng khác thì nhắc ngay (`/api/bookmark-info`). Không thêm key vào `/api/app-info` vì launcher cũ so khớp đúng 2 key.

### 2026-12-24 (phát hành v2.9)
- `build_zip_linux.sh` và `build_portable.ps1` đóng gói qua `make_zip.py`: gói còn khoảng 168 MB (v2.8: 230 MB). Tính năng không đổi.

### 2026-12-24 (thử giảm dung lượng gói portable)
- Thêm `windows-portable/make_zip.py`: nén `dist/TraCuuHoaDon`, bỏ lúc đóng gói phần thư viện không dùng (mô hình det của ddddocr, DLL video của OpenCV, AVIF, sympy, mpmath, pip, tests). Gói thử 168 MB so với 230 MB. Chưa nối vào `build_zip_linux.sh` / `build_portable.ps1`.

### 2026-12-24 (phát hành v2.8)
- Gói portable v2.8: bảng kê và bảng kết quả thêm địa chỉ người bán, CCCD; sửa phí và chiết khấu trong Excel chi tiết; cảnh báo khi số lượng rất lớn.

### 2026-12-24 (bảng kê khớp file web GDT)
- So với Excel web GDT xuất (mua vào máy tính tiền): thêm cột **Địa chỉ người bán** (`nbdchi`) và **Căn cước công dân** (`nmcccd`).
- Hóa đơn không có số tiền (vd tiền chưa thuế, thuế) thì để trống, không ghi 0. HĐ bị thay thế/hủy có số tiền vẫn ghi 0.
- Bỏ dòng ghi chú cũ "GDT bắt nhập mã xác nhận mỗi trang" khi chọn máy tính tiền.
- Web GDT đòi captcha khi **xuất Excel** (tìm kiếm thì không).

### 2026-12-24 (Excel chi tiết: phí cộng lặp; bảng kê thiếu trường)
- Phí (`tgtphi`) là số cấp hóa đơn nhưng ghi ở mọi dòng hàng → Tổng thanh toán cộng trùng. Nay chỉ ghi ở dòng đầu. Chiết khấu cấp hóa đơn (cột R) chưa đổi.
- Bảng kê: giao diện quên gửi `nbdchi`, `nmcccd` (`LIST_KEYS`) nên hai cột mới bị trống. Đã thêm, có test giữ `LIST_KEYS` khớp `generate_list_excel`.

### 2026-12-24 (Excel chi tiết: chiết khấu cấp hóa đơn)
- Trước: `ttcktmai` ghi ở mọi dòng và luôn bị trừ sau thuế. Nay chỉ ghi ở dòng đầu; `_discount_to_subtract()` so tổng các dòng với `tgtcthue`: đã trừ sẵn thì không trừ, chưa trừ thì trừ trước thuế, không khớp thì giữ số theo dòng (cột Chênh lệch tô màu).
- Hóa đơn nhiều thuế suất: chiết khấu trừ vào thuế của dòng đầu, lệch (nếu có) hiện ở cột Chênh lệch.

### 2026-12-24 (cảnh báo khi số lượng rất lớn)
- Tìm ra trên 2.000 hóa đơn: hiện dòng nhắc thời gian còn lại (không chặn). Hộp xác nhận xuất chi tiết/PDF/XML ghi theo giờ; trên 30 phút thì nhắc để máy không ngủ, Excel thì gợi ý bảng kê.

### 2026-12-24 (bảng kết quả)
- Thêm cột Địa chỉ người bán, Căn cước công dân cho khớp Excel bảng kê (tắt được ở "Cột hiển thị").

### 2026-12-24 (phát hành v2.7)
- Gồm hai mục bên dưới: theo web GDT mới và tìm kiếm nhiều trang.
- `windows-portable/build_portable.ps1`: tên zip v2.7.

### 2026-12-24 (GDT bỏ captcha và giới hạn 10 ngày với HĐ máy tính tiền)
- **Quan sát trên web GDT thật** (bán ra và mua vào, máy tính tiền): không gọi `/captcha`, không gửi `ckey`, tìm 30 ngày trong 1 request.
- App gọi **không captcha** và **cả tháng** trước. GDT đòi captcha (401 "captcha" hoặc lỗi thiếu `ckey`) thì giải như cũ; GDT trả 400 "lớn hơn 10 ngày" thì tìm lại theo đợt ≤ 10 ngày. Không xoá code cũ để GDT bật lại vẫn chạy.
- Khi stream, đợt dài nhất gọi trước để việc từ chối xảy ra trước khi trả dòng nào; `resume` nhớ cách chia (`split`).
- Sửa nhãn `ttxly=7`: "Đã kiểm tra **định kỳ** HĐĐT không có mã" (đúng như web GDT), cả giao diện và Excel.
- Máy tính tiền + CCCD: giữ kết quả kiểm tra như web GDT (mua vào mặc định `ttxly==8`, bán ra giữ mục đã chọn; trước đây app bỏ).
- Máy tính tiền + "Hóa đơn ủy nhiệm": trả 0 kết quả kèm giải thích, không gọi GDT (web GDT cũng vậy; trước đây app lờ ô này và trả tất cả). HĐ điện tử + CCCD giữ nguyên `nmcccd`, không `ttxly` (web GDT gửi `nmcmnd` và bị lỗi 500 — chủ dự án quyết định không đổi).
- Đối chiếu form web GDT: danh sách trạng thái, kết quả kiểm tra, ký hiệu mẫu số không thiếu mục nào.

### 2026-12-24 (tìm kiếm nhiều trang)

- Sửa lỗi cắt âm thầm ở 10.000 HĐ/tháng (`MAX_PAGES` 200 → 2000); tải được ít hơn
  tổng GDT báo thì cảnh báo.
- `/ws/search` với `stream: true` gửi `rows` từng trang (kèm mốc `resume`) và `wait`
  khi 429. Trang đầu của mọi nhóm/đợt được lấy trước để biết tổng ngay
  (`_search_stream`). Huỷ/lỗi giữa chừng giữ phần đã tải, "Tải tiếp" gọi từ mốc đó; xuất khi
  chưa đủ thì hỏi lại.

### 2026-12-24 (phát hành v2.6)

- `windows-portable/build_portable.ps1`: tên zip v2.6.

### 2026-12-24 (PDF báo thiếu, hỏi lại khi xuất nhiều, tích chọn)

- `generate_and_merge_pdfs(missing=[...])` → message `done` có `count`/`failed`,
  ZIP nhiều batch kèm `_hoa_don_thieu.txt`.
- Excel chi tiết / PDF / XML trên `CONFIRM_OVER` (100) hóa đơn thì hỏi lại.
- Ô tích từng dòng + chọn tất cả (theo ô lọc, mọi trang): 4 nút xuất chỉ lấy
  dòng đã tích; không tích thì xuất tất cả như cũ.

### 2026-12-24 (phát hành v2.5)

- `windows-portable/build_portable.ps1`: tên zip v2.5.

### 2026-12-24 (xem / tải từng hóa đơn)

- Cột "Thao tác" trên bảng: Xem (PDF mở tab mới, `?inline=1`), PDF, XML — dùng
  lại `/ws/print-pdf`, `/ws/download-xml` với 1 hóa đơn; file đặt tên theo
  `pdf_export.invoice_file_stem`, XML trả thẳng (không nén).

### 2026-12-24 (tải XML, bảng kê, huỷ tìm kiếm)

- `pdf_export.generate_xml_zip` + `/ws/download-xml`: gọi export-xml tuần tự,
  gom `invoice.xml` (giữ nguyên byte) vào ZIP, tên `ngày_MST bán_mẫu+ký hiệu_số`.
- `excel_export.generate_list_excel` + `POST /api/export-list`: bảng kê 1
  dòng/hóa đơn từ kết quả đang có, không gọi GDT; HĐ bị thay thế/hủy ghi 0.
- `/ws/search` huỷ được (`_run_cancellable` nhận thêm `inbox` cho captcha).
- Cả 2 tính năng xuất nằm trong module cũ vì `updater.py` bản đã cài chỉ đồng
  bộ danh sách file cố định — thêm file `.py` mới sẽ làm hỏng bản cũ khi tự cập nhật.

### 2026-12-24 (phát hành v2.4)

- `windows-portable/build_portable.ps1`: tên zip v2.4.

### 2026-12-24 (lỗi ô ngày, nút xuất, phím Esc)

- `templates/index.html`: nhập ngày sai rồi bấm "Đặt lại"/nút khoảng ngày/chọn lịch không còn kẹt "Ngày chưa đúng dạng" (xoá cờ `dataset.bad` khi ghi lại ô chữ); nút Xuất Excel / In PDF ghi số hóa đơn sẽ xuất, "(tất cả N)" khi đang lọc nhanh; `Esc` đóng bảng "Cột hiển thị".

### 2026-12-24 (429 khi tìm nhiều trang)

- `api_search.py`: `_fetch_page` gặp 429 thử lại 4 lần, chờ 5/10/20/40 giây (trước: 1 lần sau 5 giây, lỗi là mất cả các trang đã lấy); hết lượt thì báo lỗi tiếng Việt.
- `tests/test_captcha.py`: 2 test cho 429 liên tiếp.

### 2026-12-23 (hộp Thông tin)

- `templates/index.html`: nút "Thông tin" ở thanh trên mở hộp có link releases/latest (nút Sao chép) để chia sẻ, mail góp ý, cách gửi nhật ký; dòng cuối trang rút còn mail góp ý.

### 2026-12-23 (thêm mail liên hệ)

- `templates/index.html`, `README.md`, `windows-portable/templates/{README_USER.txt,launcher.py,updater.py}`: thêm địa chỉ lienhe@madu.id.vn để người dùng góp ý (không ghi "hỗ trợ" vì phi lợi nhuận), kèm cách gửi nhật ký. Hộp thoại "cần file ZIP mới" trỏ tới trang releases.

### 2026-12-23 (giao diện mới + viết lại chữ trên trang)

- `templates/index.html`: cột trái (tài khoản, bộ lọc, nút Tìm kiếm dính đáy), phần phải là danh sách hóa đơn; màn hình trống khi chưa có kết quả; màu mực xanh, dòng tổng kẻ đôi; dưới 980px thì xếp chồng. Không đổi logic JS và id.
- Chữ: "Phiên đăng nhập" → "Tài khoản GDT"/"kết nối", bỏ bớt "Bookmarklet", cảnh báo ngắn lại. Tên trường giữ như cổng GDT.
- Vòng 2: cột "Tổng thanh toán" ghim bên phải (bỏ ghim dưới 980px); CCCD/mẫu số/số/ký hiệu/ủy nhiệm gom vào "Lọc thêm", đang lọc thì hiện "(đang lọc N ô)"; khối tài khoản gọn; sửa lỗi console sau "Tắt ứng dụng".

### 2026-12-23 (gói portable gọn hơn, bỏ script dev)

- Gói zip: ngoài cùng chỉ còn `TraCuuHoaDon.vbs`, `README_USER.txt`, `app/`, `runtime/`, `system/`. `launcher.py`, `updater.py`, `update.ini`, `update_state.json` chuyển vào `system/`. Chưa máy nào cài v2.0 nên không giữ tương thích bố trí cũ.
- Xoá `setup.bat`, `start.bat`; lệnh chạy cho lập trình viên nằm trong `README.md`.
- README và README_USER: chỉ dùng cho tài khoản của mình hoặc được ủy quyền; chỉ tải file portable, không tải Source code.

### 2026-12-16 (bản công khai đầu tiên)

- Repo công khai, bắt đầu lịch sử mới (1 commit) từ code của repo private cũ. Lịch sử thay đổi chi tiết trước đây không đưa sang vì có chứa dữ liệu hóa đơn thật.
- `invoice_template.xlsx`: chỉ còn tiêu đề và header (6 dòng đầu), không còn dữ liệu.
- Test dùng số liệu ẩn danh (ký hiệu/số HĐ, MST giả).
- Bỏ hẳn bản Docker (Dockerfile, docker-compose.yml, .dockerignore, run.bat, run.sh, push-image.bat); chỉ phát hành bản portable `.vbs` qua GitHub Releases. `start.bat` (chạy dev) chỉ nghe 127.0.0.1.
- Gói zip portable không còn `start.bat` (chế độ debug: `runtime\python.exe launcher.py`).
- Thêm `LICENSE` (MIT) + miễn trừ trách nhiệm trong `README.md` và `README_USER.txt`.
