TRA CỨU HÓA ĐƠN ĐIỆN TỬ — HƯỚNG DẪN SỬ DỤNG
=============================================

YÊU CẦU:
- Máy đã cài sẵn Google Chrome (https://www.google.com/chrome/).
- Không cần cài Python, không cần Docker.

LƯU Ý:
- Đây là công cụ KHÔNG CHÍNH THỨC, không thuộc Tổng cục Thuế.
- Chỉ dùng cho tài khoản và hóa đơn của chính bạn, hoặc của đơn vị đã ủy quyền cho bạn.
  Không dùng để truy cập tài khoản hay dữ liệu của người khác khi chưa được phép.
- Số liệu Excel/PDF chỉ để tham khảo, hãy đối chiếu với cổng hoadondientu.gdt.gov.vn trước khi dùng.
- Người dùng tự chịu trách nhiệm khi sử dụng (xem LICENSE trên GitHub).

CÁCH CHẠY:
1. Giải nén toàn bộ thư mục này ra một vị trí cố định (ví dụ: D:\TraCuuHoaDon).
2. Double-click file "TraCuuHoaDon.vbs" (không hiện cửa sổ đen nào).
3. Trình duyệt mở ngay trang "Đang khởi động…", đợi vài giây sẽ tự chuyển vào ứng dụng.
4. Đăng nhập theo hướng dẫn ở bước ① trên trang, rồi tra cứu bình thường.
   (Mở lại .vbs khi ứng dụng đang chạy chỉ mở thêm tab trình duyệt, không sao cả.)

DỪNG ỨNG DỤNG:
- Bấm nút "Tắt ứng dụng" ở góc phải trên của trang web, xác nhận là xong.

XEM LOG KHI GẶP LỖI:
- Không cần mở các thư mục app, runtime, system.
- File "app.log" trong thư mục này là log khởi động của lần chạy gần nhất (xem mục GÓP Ý / BÁO LỖI).

GÓP Ý / BÁO LỖI:
- Gửi mail tới lienhe@madu.id.vn
- Báo lỗi thì hãy mô tả lỗi, có thể gửi kèm nhật ký:
    + Lỗi khi tìm kiếm, xuất Excel/PDF: trên trang web bấm "Xem nhật ký chi tiết", rồi "Tải về"
      (làm ngay khi gặp lỗi, tải lại trang là mất).
    + Lỗi không mở được ứng dụng: gửi file "app.log" trong thư mục này.
- Nhật ký có thể chứa MST và số hóa đơn, hãy xem qua và che phần không muốn chia sẻ.

CẬP NHẬT TỰ ĐỘNG:
- Mỗi lần mở ứng dụng, ứng dụng tự kiểm tra bản mới trên mạng.
- Nếu có bản mới sẽ hiện hộp thoại hỏi "Cập nhật ngay?":
    + Yes = cập nhật rồi khởi động bản mới
    + No  = bỏ qua, chạy bản hiện tại
- Nếu ứng dụng đang chạy sẵn, hộp thoại sẽ nhắc bấm "Tắt ứng dụng" rồi mở lại để cập nhật.
- Nếu mất mạng/lỗi, ứng dụng vẫn chạy bình thường với bản hiện tại.

NÂNG CẤP THỦ CÔNG BẰNG FILE ZIP (chỉ khi được yêu cầu —
ví dụ bản cập nhật lớn đổi thư viện, hộp thoại sẽ báo "cần file ZIP mới"):
- Xóa toàn bộ thư mục cũ.
- Giải nén bản mới vào cùng vị trí.
- Chạy lại TraCuuHoaDon.vbs như bình thường.

LƯU Ý:
- File Excel/PDF tải về nằm trong thư mục Tải xuống (Downloads) của trình duyệt.
- Nếu Windows Defender / SmartScreen cảnh báo khi chạy, chọn "More info" -> "Run anyway"
  (đây là file thông thường, cảnh báo xảy ra với file tải từ nguồn không xác định).
